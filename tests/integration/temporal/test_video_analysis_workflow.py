"""VideoAnalysisWorkflow multimodal fan-out orchestration across dedicated worker pools."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from ddf.application.storage import StoredObjectRef
from temporalio import activity
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.audio.dtos import AudioChunk
from src.application.images.dtos import NormalizedImageSource
from src.application.inference import InferenceResultRef, InferenceTarget, ModelRef
from src.application.ingestion.dtos import ScanTarget
from src.application.ocr.dtos import OcrTask
from src.application.transcription.dtos import (
    PreparedRecognition,
    RecognitionTarget,
    RecognitionTask,
    TranscriptionSpec,
)
from src.application.transcription.routing import TranscriptionRoute
from src.application.transcription.types import RecognitionMode
from src.application.vision.dtos import VisionTask
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    ArtifactStageSpec,
    AssembleTranscriptInput,
    AssembleVideoInput,
    CompleteProcessingInput,
    FinalizedJobOutput,
    PrepareAudioChunksInput,
    StageArtifactInput,
    TaskOutcome,
    TranscriptionPlan,
    VideoExecutionPlan,
)
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    STORAGE_QUEUE,
    TRANSCRIPTION_TASK_QUEUE,
    VIDEO_TASK_QUEUE,
    VISION_TASK_QUEUE,
)
from src.infra.temporal.workflows.video_analysis import VideoAnalysisWorkflow

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_video_analysis_workflow_fans_out_micro_batches_and_publishes_multiple_artifacts() -> None:
    job_id = uuid4()
    ocr_batches: list[int] = []
    vision_batches: list[int] = []
    staged_types: list[str] = []
    completed_inputs: list[CompleteProcessingInput] = []
    purged: list[UUID] = []

    def _make_tasks(count: int) -> tuple[tuple[OcrTask, ...], tuple[VisionTask, ...]]:
        ocr_list: list[OcrTask] = []
        vis_list: list[VisionTask] = []
        for idx in range(count):
            key = f"processing/{job_id}/frames/{idx:08d}.png"
            src = NormalizedImageSource(ref=StoredObjectRef(key=key), width=1280, height=720)
            ocr_list.append(
                OcrTask(
                    target=InferenceTarget(
                        job_id=job_id,
                        step=f"video:{idx:08d}:ocr",
                        model=ModelRef(provider="rapidocr", id="fast"),
                        source_key=key,
                    ),
                    source=src,
                    languages=("ru",),
                )
            )
            vis_list.append(
                VisionTask(
                    target=InferenceTarget(
                        job_id=job_id,
                        step=f"video:{idx:08d}:vision",
                        model=ModelRef(provider="aitunnel", id="v1"),
                        source_key=key,
                    ),
                    source=src,
                    language="ru",
                    prompt_version="v1",
                    prompt="Describe",
                    max_output_tokens=256,
                    max_image_side=1280,
                )
            )
        return tuple(ocr_list), tuple(vis_list)

    @activity.defn(name=ActivityName.START_PROCESSING)
    async def start(jid: UUID) -> ProcessingStatus:
        assert jid == job_id
        return ProcessingStatus.RUNNING

    @activity.defn(name=ActivityName.PREPARE_VIDEO_PLAN)
    async def prepare_plan(jid: UUID) -> VideoExecutionPlan:
        ocr_tasks, vision_tasks = _make_tasks(20)  # 20 frames -> 2 micro-batches (16 + 4)
        return VideoExecutionPlan(
            ocr_provider="rapidocr",
            ocr_tasks=ocr_tasks,
            vision_tasks=vision_tasks,
            audio_plan=TranscriptionPlan(
                job_id=jid,
                source_key=f"processing/{jid}/audio.wav",
                source_version_id=None,
                spec=TranscriptionSpec(),
                route=TranscriptionRoute(
                    model=ModelRef(provider="aitunnel", id="whisper-1"),
                    mode=RecognitionMode.DIRECT,
                ),
                output_key=f"processing/{jid}/result/transcript.json",
                step_prefix="video:audio",
                offset_ms=5_000,
            ),
            best_effort=False,
        )

    @activity.defn(name=ActivityName.EXECUTE_OCR_BATCH)
    async def ocr_batch(tasks: tuple[OcrTask, ...]) -> tuple[TaskOutcome, ...]:
        ocr_batches.append(len(tasks))
        return tuple(
            TaskOutcome(step=t.target.step, ref=InferenceResultRef(call_id=uuid4(), object_key=f"{t.target.step}.json"))
            for t in tasks
        )

    @activity.defn(name=ActivityName.EXECUTE_VISION_BATCH)
    async def vision_batch(tasks: tuple[VisionTask, ...]) -> tuple[TaskOutcome, ...]:
        vision_batches.append(len(tasks))
        return tuple(
            TaskOutcome(step=t.target.step, ref=InferenceResultRef(call_id=uuid4(), object_key=f"{t.target.step}.json"))
            for t in tasks
        )

    @activity.defn(name=ActivityName.PREPARE_AUDIO_CHUNKS)
    async def prep_audio(req: PrepareAudioChunksInput) -> PreparedRecognition:
        chunk = AudioChunk(index=0, start_ms=0, end_ms=1000, accepted_start_ms=0, accepted_end_ms=1000)
        return PreparedRecognition(
            mode=RecognitionMode.DIRECT,
            duration_ms=1000,
            targets=(RecognitionTarget(object_key="chunk-0.wav", chunk=chunk),),
        )

    @activity.defn(name=ActivityName.EXECUTE_SPEECH_BATCH)
    async def speech_batch(tasks: tuple[RecognitionTask, ...]) -> tuple[TaskOutcome, ...]:
        return tuple(
            TaskOutcome(step=t.target.step, ref=InferenceResultRef(call_id=uuid4(), object_key="stt-0.json"))
            for t in tasks
        )

    @activity.defn(name=ActivityName.ASSEMBLE_TRANSCRIPT)
    async def assemble_stt(req: AssembleTranscriptInput) -> str:
        assert req.offset_ms == 5_000
        return req.output_key

    @activity.defn(name=ActivityName.ASSEMBLE_VIDEO_RESULTS)
    async def assemble_video(req: AssembleVideoInput) -> FinalizedJobOutput:
        assert len(req.ocr_outcomes) == 20
        assert len(req.vision_outcomes) == 20
        assert req.audio_outcome.transcript_ready is True
        return FinalizedJobOutput(
            summary={"selected_frames_count": 20},
            artifacts=(
                ArtifactStageSpec(artifact_type="transcript", filename="transcript.json"),
                ArtifactStageSpec(
                    artifact_type="timeline",
                    filename="timeline.jsonl",
                    content_type="application/x-ndjson",
                ),
            ),
        )

    @activity.defn(name=ActivityName.STAGE_ARTIFACT)
    async def stage(req: StageArtifactInput) -> UUID:
        staged_types.append(req.spec.artifact_type)
        return uuid4()

    @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
    async def resolve_scan(_asset_id: UUID) -> ScanTarget | None:
        return None

    @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
    async def complete(req: CompleteProcessingInput) -> None:
        completed_inputs.append(req)

    @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
    async def purge(jid: UUID) -> None:
        purged.append(jid)

    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[VideoAnalysisWorkflow],
            activities=[start, assemble_video, stage, complete],
        ),
        Worker(env.client, task_queue=VIDEO_TASK_QUEUE, activities=[prepare_plan]),
        Worker(env.client, task_queue=OCR_LOCAL_TASK_QUEUE, activities=[ocr_batch]),
        Worker(env.client, task_queue=VISION_TASK_QUEUE, activities=[vision_batch]),
        Worker(env.client, task_queue=TRANSCRIPTION_TASK_QUEUE, activities=[prep_audio, speech_batch, assemble_stt]),
        Worker(env.client, task_queue=CORE_QUEUE, activities=[resolve_scan]),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=[purge]),
    ):
        await env.client.execute_workflow(
            VideoAnalysisWorkflow.run,
            job_id,
            id=f"processing:{job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )

    assert sorted(ocr_batches) == [4, 16]
    assert sorted(vision_batches) == [4, 16]
    assert sorted(staged_types) == ["timeline", "transcript"]
    assert len(completed_inputs) == 1
    assert len(completed_inputs[0].artifacts) == 2
    assert purged == [job_id]
