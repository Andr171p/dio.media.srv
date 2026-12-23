"""VideoAnalysisWorkflow: fan-out по пулам воркеров, частичные ретраи, политики отказов и отмена.

Гарантии:
- кадр передаётся в OCR и Vision один раз, батчи режутся по 16 и уходят в свои очереди;
- retryable-ошибка в микро-батче повторяет только упавшие кадры с ``attempt + 1`` (без двойной оплаты остальных);
- ``rapidocr`` идёт в ``media.ocr.local`` без повторов, облачный OCR - в ``media.ocr.cloud`` с повторами;
- ``BEST_EFFORT`` публикует доступный результат при падении ветки, ``STRICT`` переводит задачу в FAILED
  и чистит workspace в ``media.storage``;
- отмена посреди параллельных веток останавливает activities и async polling без публикации.
"""

from __future__ import annotations

from typing import Literal

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from ddf.application.storage import StoredObjectRef
from temporalio import activity
from temporalio.client import WorkflowFailureError, WorkflowHandle
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError, is_cancelled_exception
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.audio.dtos import AudioChunk
from src.application.images.dtos import NormalizedImageSource
from src.application.inference import ModelRef
from src.application.ingestion.dtos import ScanTarget
from src.application.ocr.dtos import OcrExecution
from src.application.transcription.dtos import (
    PreparedRecognition,
    RecognitionResultRef,
    RecognitionTarget,
    RecognitionTask,
    TranscriptionSpec,
)
from src.application.transcription.routing import TranscriptionRoute
from src.application.transcription.types import RecognitionMode
from src.application.vision.dtos import VisionExecution
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    ArtifactStageSpec,
    AssembleTranscriptInput,
    AssembleVideoInput,
    BatchImageItem,
    CollectSpeechTaskInput,
    CompleteProcessingInput,
    FinalizedJobOutput,
    OcrBatch,
    PlannedFrame,
    PrepareAudioChunksInput,
    StageArtifactInput,
    TaskOutcome,
    TranscriptionPlan,
    VideoAudioOutcome,
    VideoExecutionPlan,
    VisionBatch,
)
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_CLOUD_TASK_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    STORAGE_QUEUE,
    TRANSCRIPTION_TASK_QUEUE,
    VIDEO_TASK_QUEUE,
    VISION_TASK_QUEUE,
)
from src.infra.temporal.workflows.video_analysis import VideoAnalysisWorkflow

pytestmark = pytest.mark.integration

INJECTED_FAILURE = "InjectedFailure"

type CallItems = tuple[tuple[str, int], ...]
type Capability = Literal["ocr", "vision"]


def _frame_index(step: str) -> int:
    return int(step.split(":")[1])


@dataclass
class VideoFakes:
    frames: int = 20
    ocr_provider: str | None = "rapidocr"
    vision: bool = True
    transcription: RecognitionMode | None = RecognitionMode.DIRECT
    best_effort: bool = False
    retryable_frames: dict[str, frozenset[int]] = field(default_factory=dict)
    failing_activity: str | None = None
    blocked: frozenset[Capability] = frozenset()
    cancellation_grace_seconds: float = 0.0
    async_speech_ready: bool = True

    job_id: UUID = field(default_factory=uuid4)
    status: ProcessingStatus = ProcessingStatus.RUNNING
    ocr_calls: list[tuple[str, CallItems]] = field(default_factory=list)
    vision_calls: list[CallItems] = field(default_factory=list)
    vision_scheduled_at: list[datetime] = field(default_factory=list)
    speech_checks: int = 0
    speech_collects: int = 0
    assembled: list[AssembleVideoInput] = field(default_factory=list)
    completed: list[CompleteProcessingInput] = field(default_factory=list)
    failure_codes: list[str] = field(default_factory=list)
    purged_on: list[str] = field(default_factory=list)
    active_batches: int = 0
    active_batches_at_purge: int | None = None
    started: dict[Capability, asyncio.Event] = field(default_factory=lambda: defaultdict(asyncio.Event))
    cancelled: dict[Capability, asyncio.Event] = field(default_factory=lambda: defaultdict(asyncio.Event))
    speech_polling: asyncio.Event = field(default_factory=asyncio.Event)

    async def _fail_if_requested(self, name: str) -> None:
        if self.failing_activity != name:
            return
        await asyncio.gather(*(self.started[capability].wait() for capability in self.blocked))
        raise ApplicationError(f"{name} failed", type=INJECTED_FAILURE, non_retryable=True)

    async def _run_batch(
        self, capability: Capability, name: str, items: tuple[BatchImageItem, ...]
    ) -> tuple[TaskOutcome, ...]:
        self.started[capability].set()
        await self._fail_if_requested(name)
        self.active_batches += 1
        try:
            while capability in self.blocked:
                activity.heartbeat()
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            await asyncio.sleep(self.cancellation_grace_seconds)
            self.cancelled[capability].set()
            raise
        finally:
            self.active_batches -= 1
        return self._outcomes(capability, items)

    def _outcomes(self, capability: str, items: tuple[BatchImageItem, ...]) -> tuple[TaskOutcome, ...]:
        retryable = self.retryable_frames.get(capability, frozenset())
        return tuple(
            TaskOutcome(step=item.step, error_kind="retryable", error_code="rate_limited", retry_after_seconds=2.0)
            if _frame_index(item.step) in retryable and item.attempt == 1
            else TaskOutcome(step=item.step, call_id=uuid4())
            for item in items
        )

    def _plan(self) -> VideoExecutionPlan:
        frames = tuple(
            PlannedFrame(
                index=index,
                source=NormalizedImageSource(
                    ref=StoredObjectRef(key=f"processing/{self.job_id}/preparation/frames/{index:08d}.png"),
                    width=1280,
                    height=720,
                ),
            )
            for index in range(self.frames)
        )
        ocr = (
            OcrBatch(
                job_id=self.job_id,
                execution=OcrExecution(model=ModelRef(provider=self.ocr_provider, id="ocr")),
                languages=("ru",),
            )
            if self.ocr_provider is not None
            else None
        )
        vision = (
            VisionBatch(
                job_id=self.job_id,
                execution=VisionExecution(
                    model=ModelRef(provider="aitunnel", id="gpt-5.4-mini"),
                    prompt_version="v1",
                    prompt="Describe",
                    max_output_tokens=256,
                    max_image_side=1280,
                ),
                language="ru",
            )
            if self.vision
            else None
        )
        audio_plan = (
            TranscriptionPlan(
                job_id=self.job_id,
                source_key=f"processing/{self.job_id}/preparation/audio.wav",
                source_version_id=None,
                spec=TranscriptionSpec(),
                route=TranscriptionRoute(model=ModelRef(provider="aitunnel", id="whisper-1"), mode=self.transcription),
                output_key=f"processing/{self.job_id}/result/transcript.json",
                step_prefix="video:audio",
                offset_ms=5_000,
            )
            if self.transcription is not None
            else None
        )
        return VideoExecutionPlan(
            job_id=self.job_id,
            frames=frames,
            ocr=ocr,
            vision=vision,
            audio_plan=audio_plan,
            best_effort=self.best_effort,
        )

    def processing_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.START_PROCESSING)
        async def start(job_id: UUID) -> ProcessingStatus:
            assert job_id == self.job_id
            return self.status

        @activity.defn(name=ActivityName.FAIL_PROCESSING)
        async def fail(job_id: UUID, code: str) -> ProcessingStatus:
            self.failure_codes.append(code)
            self.status = ProcessingStatus.FAILED
            return self.status

        @activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
        async def request_cancel(job_id: UUID) -> ProcessingStatus:
            self.status = ProcessingStatus.CANCELLING
            return self.status

        @activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
        async def confirm_cancel(job_id: UUID) -> ProcessingStatus:
            self.status = ProcessingStatus.CANCELLED
            return self.status

        @activity.defn(name=ActivityName.ASSEMBLE_VIDEO_RESULTS)
        async def assemble(request: AssembleVideoInput) -> FinalizedJobOutput:
            self.assembled.append(request)
            artifacts = [ArtifactStageSpec(artifact_type="timeline", filename="timeline.jsonl")]
            if request.audio_outcome.transcript_ready:
                artifacts.append(ArtifactStageSpec(artifact_type="transcript", filename="transcript.json"))
            return FinalizedJobOutput(summary={"frames": self.frames}, artifacts=tuple(artifacts))

        @activity.defn(name=ActivityName.STAGE_ARTIFACT)
        async def stage(request: StageArtifactInput) -> UUID:
            return uuid4()

        @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
        async def complete(request: CompleteProcessingInput) -> None:
            assert self.status is ProcessingStatus.RUNNING
            self.completed.append(request)
            self.status = ProcessingStatus.SUCCEEDED

        return [start, fail, request_cancel, confirm_cancel, assemble, stage, complete]

    def video_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.PREPARE_VIDEO_PLAN)
        async def prepare_plan(job_id: UUID) -> VideoExecutionPlan:
            return self._plan()

        return [prepare_plan]

    def ocr_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.EXECUTE_OCR_BATCH)
        async def ocr_batch(batch: OcrBatch) -> tuple[TaskOutcome, ...]:
            self.ocr_calls.append((activity.info().task_queue, tuple((i.step, i.attempt) for i in batch.items)))
            return await self._run_batch("ocr", ActivityName.EXECUTE_OCR_BATCH, batch.items)

        return [ocr_batch]

    def vision_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.EXECUTE_VISION_BATCH)
        async def vision_batch(batch: VisionBatch) -> tuple[TaskOutcome, ...]:
            self.vision_calls.append(tuple((i.step, i.attempt) for i in batch.items))
            self.vision_scheduled_at.append(activity.info().current_attempt_scheduled_time)
            return await self._run_batch("vision", ActivityName.EXECUTE_VISION_BATCH, batch.items)

        return [vision_batch]

    def transcription_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.PREPARE_AUDIO_CHUNKS)
        async def prepare_chunks(request: PrepareAudioChunksInput) -> PreparedRecognition:
            await self._fail_if_requested(ActivityName.PREPARE_AUDIO_CHUNKS)
            chunk = AudioChunk(index=0, start_ms=0, end_ms=1_000, accepted_start_ms=0, accepted_end_ms=1_000)
            return PreparedRecognition(
                mode=request.route.mode,
                duration_ms=1_000,
                targets=(RecognitionTarget(object_key=f"processing/{self.job_id}/audio/chunk-0.wav", chunk=chunk),),
            )

        @activity.defn(name=ActivityName.EXECUTE_SPEECH_BATCH)
        async def speech_batch(tasks: tuple[RecognitionTask, ...]) -> tuple[TaskOutcome, ...]:
            return tuple(TaskOutcome(step=task.target.step, call_id=uuid4()) for task in tasks)

        @activity.defn(name=ActivityName.SUBMIT_SPEECH_TASK)
        async def submit(task: RecognitionTask) -> UUID:
            return uuid4()

        @activity.defn(name=ActivityName.CHECK_SPEECH_TASK)
        async def check(call_id: UUID) -> bool:
            self.speech_checks += 1
            self.speech_polling.set()
            return self.async_speech_ready

        @activity.defn(name=ActivityName.COLLECT_SPEECH_TASK)
        async def collect(request: CollectSpeechTaskInput) -> RecognitionResultRef:
            self.speech_collects += 1
            return RecognitionResultRef(chunk_index=0, call_id=request.call_id, object_key="stt.json")

        @activity.defn(name=ActivityName.ASSEMBLE_TRANSCRIPT)
        async def assemble_transcript(request: AssembleTranscriptInput) -> str:
            assert request.offset_ms == 5_000
            return request.output_key

        return [prepare_chunks, speech_batch, submit, check, collect, assemble_transcript]

    def core_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_scan_target(asset_id: UUID) -> ScanTarget | None:
            return None

        return [resolve_scan_target]

    def storage_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            self.purged_on.append(activity.info().task_queue)
            self.active_batches_at_purge = self.active_batches

        return [purge]


@asynccontextmanager
async def video_workers(env: WorkflowEnvironment, fakes: VideoFakes) -> AsyncIterator[None]:
    ocr = fakes.ocr_activities()
    async with (
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[VideoAnalysisWorkflow],
            activities=fakes.processing_activities(),
        ),
        Worker(env.client, task_queue=VIDEO_TASK_QUEUE, activities=fakes.video_activities()),
        Worker(
            env.client,
            task_queue=OCR_LOCAL_TASK_QUEUE,
            activities=ocr,
            max_heartbeat_throttle_interval=timedelta(seconds=1),
        ),
        Worker(
            env.client,
            task_queue=OCR_CLOUD_TASK_QUEUE,
            activities=ocr,
            max_heartbeat_throttle_interval=timedelta(seconds=1),
        ),
        Worker(
            env.client,
            task_queue=VISION_TASK_QUEUE,
            activities=fakes.vision_activities(),
            max_heartbeat_throttle_interval=timedelta(seconds=1),
        ),
        Worker(env.client, task_queue=TRANSCRIPTION_TASK_QUEUE, activities=fakes.transcription_activities()),
        Worker(env.client, task_queue=CORE_QUEUE, activities=fakes.core_activities()),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=fakes.storage_activities()),
    ):
        yield


@pytest.fixture
async def video_env() -> AsyncIterator[WorkflowEnvironment]:
    async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
        yield env


async def _execute(env: WorkflowEnvironment, fakes: VideoFakes) -> None:
    async with video_workers(env, fakes):
        await env.client.execute_workflow(
            VideoAnalysisWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )


async def test_frames_fan_out_once_per_capability_and_publish_both_artifacts(video_env: WorkflowEnvironment) -> None:
    fakes = VideoFakes(frames=20)

    await _execute(video_env, fakes)

    assert sorted(len(items) for _, items in fakes.ocr_calls) == [4, 16]
    assert sorted(len(items) for items in fakes.vision_calls) == [4, 16]
    assert {queue for queue, _ in fakes.ocr_calls} == {OCR_LOCAL_TASK_QUEUE}
    (assembled,) = fakes.assembled
    assert all(outcome.succeeded for outcome in assembled.ocr_outcomes.values())
    assert len(assembled.ocr_outcomes) == len(assembled.vision_outcomes) == 20
    assert assembled.audio_outcome == VideoAudioOutcome(transcript_ready=True)
    (completed,) = fakes.completed
    assert sorted(artifact.artifact_type for artifact in completed.artifacts) == ["timeline", "transcript"]
    assert fakes.status is ProcessingStatus.SUCCEEDED
    assert fakes.purged_on == [STORAGE_QUEUE]


async def test_retryable_frames_are_resubmitted_alone_with_next_attempt(video_env: WorkflowEnvironment) -> None:
    fakes = VideoFakes(
        frames=16,
        ocr_provider=None,
        transcription=None,
        retryable_frames={"vision": frozenset({3, 11})},
    )

    await _execute(video_env, fakes)

    first, second = fakes.vision_calls
    assert len(first) == 16 and {attempt for _, attempt in first} == {1}
    assert second == (("video:00000003:vision", 2), ("video:00000011:vision", 2))
    assert fakes.vision_scheduled_at[1] - fakes.vision_scheduled_at[0] >= timedelta(seconds=2)
    (assembled,) = fakes.assembled
    assert all(outcome.succeeded for outcome in assembled.vision_outcomes.values())
    assert fakes.status is ProcessingStatus.SUCCEEDED


@pytest.mark.parametrize(
    ("provider", "queue", "expected_rounds"),
    [
        pytest.param("rapidocr", OCR_LOCAL_TASK_QUEUE, 1, id="local-no-retry"),
        pytest.param("yandex_cloud", OCR_CLOUD_TASK_QUEUE, 2, id="cloud-retries"),
    ],
)
async def test_ocr_provider_selects_queue_and_retry_budget(
    video_env: WorkflowEnvironment,
    provider: str,
    queue: str,
    expected_rounds: int,
) -> None:
    fakes = VideoFakes(
        frames=4,
        ocr_provider=provider,
        vision=False,
        transcription=None,
        best_effort=True,
        retryable_frames={"ocr": frozenset({1})},
    )

    await _execute(video_env, fakes)

    assert {used_queue for used_queue, _ in fakes.ocr_calls} == {queue}
    assert len(fakes.ocr_calls) == expected_rounds
    (assembled,) = fakes.assembled
    assert assembled.ocr_outcomes["video:00000001:ocr"].succeeded is (expected_rounds > 1)


@pytest.mark.parametrize(
    "failing_activity",
    [ActivityName.PREPARE_AUDIO_CHUNKS, ActivityName.EXECUTE_VISION_BATCH],
    ids=["audio-branch", "vision-batch"],
)
async def test_best_effort_publishes_available_results_when_branch_fails(
    video_env: WorkflowEnvironment,
    failing_activity: str,
) -> None:
    fakes = VideoFakes(frames=4, best_effort=True, failing_activity=failing_activity)

    await _execute(video_env, fakes)

    (assembled,) = fakes.assembled
    if failing_activity == ActivityName.PREPARE_AUDIO_CHUNKS:
        assert assembled.audio_outcome == VideoAudioOutcome(transcript_ready=False, failed_count=1)
        assert all(outcome.succeeded for outcome in assembled.vision_outcomes.values())
    else:
        assert assembled.audio_outcome.transcript_ready is True
        assert {(o.succeeded, o.error_kind, o.error_code) for o in assembled.vision_outcomes.values()} == {
            (False, "permanent", INJECTED_FAILURE)
        }
    assert all(outcome.succeeded for outcome in assembled.ocr_outcomes.values())
    assert len(fakes.completed) == 1
    assert fakes.failure_codes == []
    assert fakes.status is ProcessingStatus.SUCCEEDED


@pytest.mark.parametrize(
    ("failing_activity", "transcription", "running_siblings"),
    [
        pytest.param(
            ActivityName.PREPARE_AUDIO_CHUNKS,
            RecognitionMode.DIRECT,
            frozenset({"ocr", "vision"}),
            id="audio-branch",
        ),
        pytest.param(ActivityName.EXECUTE_VISION_BATCH, None, frozenset({"ocr"}), id="vision-batch"),
    ],
)
async def test_strict_failure_stops_sibling_batches_before_failing_and_purging(
    video_env: WorkflowEnvironment,
    failing_activity: str,
    transcription: RecognitionMode | None,
    running_siblings: frozenset[Capability],
) -> None:
    fakes = VideoFakes(
        frames=4,
        transcription=transcription,
        failing_activity=failing_activity,
        blocked=running_siblings,
        cancellation_grace_seconds=0.5,
    )

    with pytest.raises(WorkflowFailureError):
        await _execute(video_env, fakes)

    assert {capability for capability, event in fakes.cancelled.items() if event.is_set()} == running_siblings
    assert fakes.active_batches_at_purge == 0
    assert fakes.failure_codes == [INJECTED_FAILURE]
    assert fakes.assembled == []
    assert fakes.completed == []
    assert fakes.purged_on == [STORAGE_QUEUE]
    assert fakes.status is ProcessingStatus.FAILED


def blocked_fan_out() -> VideoFakes:
    return VideoFakes(
        frames=4,
        transcription=RecognitionMode.ASYNC,
        blocked=frozenset({"vision"}),
        cancellation_grace_seconds=0.5,
        async_speech_ready=False,
    )


async def cancel_when_polling(handle: WorkflowHandle, fakes: VideoFakes) -> None:
    await asyncio.wait_for(asyncio.gather(fakes.started["vision"].wait(), fakes.speech_polling.wait()), timeout=20)
    # Отмена в момент завершения check-activity: time-skipping сервер отвечает ACTIVITY_UNKNOWN и зависает,
    # поэтому ждём, пока workflow уйдёт в таймер между опросами.
    await asyncio.sleep(0.5)
    await handle.cancel()


async def _cancel_mid_fan_out(env: WorkflowEnvironment, fakes: VideoFakes) -> tuple[WorkflowFailureError, int]:
    async with video_workers(env, fakes):
        handle = await env.client.start_workflow(
            VideoAnalysisWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )
        await cancel_when_polling(handle, fakes)
        with pytest.raises(WorkflowFailureError) as error:
            await handle.result()
        checks_after_cancel = fakes.speech_checks

    return error.value, checks_after_cancel


async def test_cancellation_stops_in_flight_batches_and_polling_before_purge(video_env: WorkflowEnvironment) -> None:
    fakes = blocked_fan_out()

    error, checks_after_cancel = await _cancel_mid_fan_out(video_env, fakes)

    assert is_cancelled_exception(error.cause)
    assert fakes.cancelled["vision"].is_set()
    assert fakes.active_batches_at_purge == 0
    assert fakes.speech_collects == 0
    assert fakes.speech_checks == checks_after_cancel
    assert fakes.assembled == []
    assert fakes.completed == []
    assert fakes.purged_on == [STORAGE_QUEUE]
    assert fakes.status is ProcessingStatus.CANCELLED
