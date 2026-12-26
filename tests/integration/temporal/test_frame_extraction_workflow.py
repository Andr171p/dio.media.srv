"""FrameExtractionWorkflow orchestration с fake activities на реальных task queues.

Гарантии:
- extract идёт на ``media.video`` и возвращает компактный ``FinalizedJobOutput`` без байтов изображений;
- N кадров дают N ``STAGE_ARTIFACT``, затем ``COMPLETE_PROCESSING`` и purge workspace;
- retryable отказ extract ретраится, после чего job публикуется;
- постоянный ``InvalidVideoError`` закрывает job без исчерпания ``STORAGE_RETRY``;
- отмена во время extract не публикует результат и не завершает job как succeeded.

Провал означает публикацию после отмены, retry-шторм на невалидном видео или утечку байтов в Temporal payload.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError, is_cancelled_exception
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.ingestion.dtos import ScanTarget
from src.application.video.exceptions import InvalidVideoError
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    ArtifactStageSpec,
    CompleteProcessingInput,
    FinalizedJobOutput,
    StageArtifactInput,
)
from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
    STORAGE_QUEUE,
    VIDEO_TASK_QUEUE,
)
from src.infra.temporal.workflows.frame_extraction import FrameExtractionWorkflow

pytestmark = pytest.mark.integration

STORAGE_RETRY_ATTEMPTS = 8
FRAME_TIMESTAMPS_MS = (1_000, 2_500, 4_000)


def payload_contains_bytes(value: object) -> bool:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return True
    if isinstance(value, dict):
        return any(payload_contains_bytes(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(payload_contains_bytes(item) for item in value)
    return False


def frame_artifacts(timestamps_ms: tuple[int, ...] = FRAME_TIMESTAMPS_MS) -> tuple[ArtifactStageSpec, ...]:
    return tuple(
        ArtifactStageSpec(
            artifact_type=f"frame:{requested_ms}",
            filename=f"frame-{requested_ms}.jpg",
            content_type="image/jpeg",
        )
        for requested_ms in timestamps_ms
    )


def frame_summary(timestamps_ms: tuple[int, ...] = FRAME_TIMESTAMPS_MS) -> dict[str, object]:
    return {
        "duration_ms": 10_000,
        "frames": [
            {
                "requested_ms": requested_ms,
                "actual_ms": requested_ms,
                "artifact": {"id": str(uuid4()), "type": f"frame:{requested_ms}"},
                "width": 1280,
                "height": 720,
            }
            for requested_ms in timestamps_ms
        ],
    }


@dataclass
class FrameExtractionFakes:
    timestamps_ms: tuple[int, ...] = FRAME_TIMESTAMPS_MS
    fail_extract_once: bool = False
    permanent_extract_failure: bool = False
    block_extract: bool = False

    job_id: UUID = field(default_factory=uuid4)
    status: ProcessingStatus = ProcessingStatus.RUNNING
    extract_calls: list[UUID] = field(default_factory=list)
    extract_queues: list[str] = field(default_factory=list)
    extract_attempts: list[int] = field(default_factory=list)
    extract_results: list[FinalizedJobOutput] = field(default_factory=list)
    stage_calls: list[StageArtifactInput] = field(default_factory=list)
    completed: list[CompleteProcessingInput] = field(default_factory=list)
    fail_calls: list[tuple[UUID, str]] = field(default_factory=list)
    request_cancel_calls: list[UUID] = field(default_factory=list)
    confirm_cancel_calls: list[UUID] = field(default_factory=list)
    purge_calls: list[UUID] = field(default_factory=list)
    purge_queues: list[str] = field(default_factory=list)
    extract_started: asyncio.Event = field(default_factory=asyncio.Event)
    extract_cancelled: asyncio.Event = field(default_factory=asyncio.Event)

    def finalized_output(self) -> FinalizedJobOutput:
        return FinalizedJobOutput(
            summary=frame_summary(self.timestamps_ms),
            artifacts=frame_artifacts(self.timestamps_ms),
        )

    def processing_activities(self) -> list[Callable]:
        fakes = self

        @activity.defn(name=ActivityName.START_PROCESSING)
        async def start_processing(job_id: UUID) -> ProcessingStatus:
            assert job_id == fakes.job_id
            return fakes.status

        @activity.defn(name=ActivityName.FAIL_PROCESSING)
        async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
            fakes.fail_calls.append((job_id, failure_code))
            fakes.status = ProcessingStatus.FAILED
            return fakes.status

        @activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
        async def request_cancellation(job_id: UUID) -> ProcessingStatus:
            fakes.request_cancel_calls.append(job_id)
            fakes.status = ProcessingStatus.CANCELLING
            return fakes.status

        @activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
        async def confirm_cancellation(job_id: UUID) -> ProcessingStatus:
            fakes.confirm_cancel_calls.append(job_id)
            fakes.status = ProcessingStatus.CANCELLED
            return fakes.status

        @activity.defn(name=ActivityName.STAGE_ARTIFACT)
        async def stage(request: StageArtifactInput) -> UUID:
            fakes.stage_calls.append(request)
            return uuid4()

        @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
        async def complete(request: CompleteProcessingInput) -> None:
            fakes.completed.append(request)
            fakes.status = ProcessingStatus.SUCCEEDED

        return [start_processing, fail_processing, request_cancellation, confirm_cancellation, stage, complete]

    def video_activities(self) -> list[Callable]:
        fakes = self

        @activity.defn(name=ActivityName.EXTRACT_FRAMES)
        async def extract_frames(job_id: UUID) -> FinalizedJobOutput:
            info = activity.info()
            fakes.extract_calls.append(job_id)
            fakes.extract_queues.append(info.task_queue)
            fakes.extract_attempts.append(info.attempt)
            fakes.extract_started.set()

            if fakes.permanent_extract_failure:
                raise InvalidVideoError("invalid video")

            if fakes.fail_extract_once and info.attempt == 1:
                raise ApplicationError("transient decode failure", type="DecodeUnavailable")

            if fakes.block_extract:
                try:
                    while True:
                        activity.heartbeat()
                        await asyncio.sleep(0.1)
                except asyncio.CancelledError:
                    fakes.extract_cancelled.set()
                    raise

            result = fakes.finalized_output()
            fakes.extract_results.append(result)
            return result

        return [extract_frames]

    def core_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_scan_target(asset_id: UUID) -> ScanTarget | None:
            return None

        @activity.defn(name=ActivityName.APPLY_SECURITY_REPORT)
        async def apply_report(request: object) -> None:
            return None

        return [resolve_scan_target, apply_report]

    def security_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.SCAN_ASSET)
        async def scan_asset(target: ScanTarget) -> object:
            raise AssertionError("scan should be skipped when resolve returns None")

        return [scan_asset]

    def storage_activities(self) -> list[Callable]:
        fakes = self

        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            fakes.purge_calls.append(job_id)
            fakes.purge_queues.append(activity.info().task_queue)

        return [purge]


@asynccontextmanager
async def frame_extraction_workers(env: WorkflowEnvironment, fakes: FrameExtractionFakes) -> AsyncIterator[None]:
    async with (
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[FrameExtractionWorkflow],
            activities=fakes.processing_activities(),
        ),
        Worker(
            env.client,
            task_queue=VIDEO_TASK_QUEUE,
            activities=fakes.video_activities(),
            max_heartbeat_throttle_interval=timedelta(seconds=1),
        ),
        Worker(env.client, task_queue=CORE_QUEUE, activities=fakes.core_activities()),
        Worker(env.client, task_queue=SECURITY_QUEUE, activities=fakes.security_activities()),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=fakes.storage_activities()),
    ):
        yield


@pytest.fixture
async def frame_extraction_env() -> AsyncIterator[WorkflowEnvironment]:
    async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
        yield env


async def _execute(env: WorkflowEnvironment, fakes: FrameExtractionFakes) -> None:
    _, start_queue = WORKFLOW_ROUTES["frame_extraction"]
    async with frame_extraction_workers(env, fakes):
        await env.client.execute_workflow(
            FrameExtractionWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=start_queue,
        )


async def test_happy_path_stages_each_frame_and_publishes(frame_extraction_env: WorkflowEnvironment) -> None:
    fakes = FrameExtractionFakes()
    expected_artifacts = frame_artifacts()

    await _execute(frame_extraction_env, fakes)

    assert fakes.extract_calls == [fakes.job_id]
    assert fakes.extract_queues == [VIDEO_TASK_QUEUE]
    assert len(fakes.extract_results) == 1
    result = fakes.extract_results[0]
    assert isinstance(result.summary, dict)
    assert result.artifacts == expected_artifacts
    assert not payload_contains_bytes(result.summary)
    assert not payload_contains_bytes(result.artifacts)
    assert len(fakes.stage_calls) == len(expected_artifacts)
    assert sorted((call.spec.artifact_type, call.spec.filename) for call in fakes.stage_calls) == sorted(
        (spec.artifact_type, spec.filename) for spec in expected_artifacts
    )
    assert {call.job_id for call in fakes.stage_calls} == {fakes.job_id}
    (completed,) = fakes.completed
    assert completed.job_id == fakes.job_id
    assert completed.result == result.summary
    assert len(completed.artifacts) == len(expected_artifacts)
    assert {artifact.artifact_type for artifact in completed.artifacts} == {
        spec.artifact_type for spec in expected_artifacts
    }
    assert fakes.fail_calls == []
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.purge_queues == [STORAGE_QUEUE]
    assert fakes.status is ProcessingStatus.SUCCEEDED


async def test_retryable_extract_failure_retries_then_succeeds(frame_extraction_env: WorkflowEnvironment) -> None:
    fakes = FrameExtractionFakes(fail_extract_once=True)

    await _execute(frame_extraction_env, fakes)

    assert fakes.extract_attempts == [1, 2]
    assert fakes.extract_queues == [VIDEO_TASK_QUEUE, VIDEO_TASK_QUEUE]
    assert len(fakes.stage_calls) == len(FRAME_TIMESTAMPS_MS)
    assert len(fakes.completed) == 1
    assert fakes.fail_calls == []
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.status is ProcessingStatus.SUCCEEDED


async def test_invalid_video_fails_without_exhausting_storage_retries(
    frame_extraction_env: WorkflowEnvironment,
) -> None:
    fakes = FrameExtractionFakes(permanent_extract_failure=True)

    with pytest.raises(WorkflowFailureError):
        await _execute(frame_extraction_env, fakes)

    assert fakes.extract_calls == [fakes.job_id]
    assert len(fakes.extract_attempts) == 1
    assert len(fakes.extract_attempts) < STORAGE_RETRY_ATTEMPTS
    assert fakes.fail_calls == [(fakes.job_id, "InvalidVideoError")]
    assert fakes.stage_calls == []
    assert fakes.completed == []
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.status is ProcessingStatus.FAILED


async def test_cancel_during_extract_does_not_publish(frame_extraction_env: WorkflowEnvironment) -> None:
    fakes = FrameExtractionFakes(block_extract=True)
    _, start_queue = WORKFLOW_ROUTES["frame_extraction"]

    async with frame_extraction_workers(frame_extraction_env, fakes):
        handle = await frame_extraction_env.client.start_workflow(
            FrameExtractionWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=start_queue,
        )
        await asyncio.wait_for(fakes.extract_started.wait(), timeout=20)
        await handle.cancel()
        with pytest.raises(WorkflowFailureError) as error:
            await handle.result()

    assert is_cancelled_exception(error.value.cause)
    assert fakes.extract_cancelled.is_set()
    assert fakes.stage_calls == []
    assert fakes.completed == []
    assert fakes.status is not ProcessingStatus.SUCCEEDED
    assert fakes.request_cancel_calls == [fakes.job_id]
    assert fakes.confirm_cancel_calls == [fakes.job_id]
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.status is ProcessingStatus.CANCELLED
