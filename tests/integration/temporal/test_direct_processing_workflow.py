"""OCR and Vision honor the same terminal lifecycle across retries and cancellation."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from ddf.application.storage import StoredObjectRef
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError, is_cancelled_exception
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.images.dtos import RawImageSource
from src.application.inference import InferenceResultRef, InferenceTarget, ModelRef
from src.application.ingestion.dtos import ScanTarget
from src.application.ocr.dtos import OcrTask
from src.application.vision.dtos import VisionTask
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    CompleteProcessingInput,
    FinalizeInferenceInput,
    StageArtifactInput,
    TaskOutcome,
)
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    STORAGE_QUEUE,
    VISION_TASK_QUEUE,
)
from src.infra.temporal.workflows.ocr import OcrWorkflow
from src.infra.temporal.workflows.vision import VisionWorkflow

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class DirectOperation:
    workflow: type[OcrWorkflow] | type[VisionWorkflow]
    compute_queue: str
    build_task: str
    batch_execute: str
    finalize: str


DIRECT_OPERATIONS = [
    pytest.param(
        DirectOperation(
            OcrWorkflow,
            OCR_LOCAL_TASK_QUEUE,
            ActivityName.BUILD_OCR_TASK,
            ActivityName.EXECUTE_OCR_BATCH,
            ActivityName.FINALIZE_OCR,
        ),
        id="ocr",
    ),
    pytest.param(
        DirectOperation(
            VisionWorkflow,
            VISION_TASK_QUEUE,
            ActivityName.BUILD_VISION_TASK,
            ActivityName.EXECUTE_VISION_BATCH,
            ActivityName.FINALIZE_VISION,
        ),
        id="vision",
    ),
]


@pytest.fixture
async def direct_env() -> AsyncIterator[WorkflowEnvironment]:
    async with await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env:
        yield env


@dataclass
class Lifecycle:
    status: ProcessingStatus = ProcessingStatus.RUNNING
    inference_fails: bool = False
    retry_publication: bool = False
    block_inference: bool = False
    fail_cleanup: bool = False
    started_inference: asyncio.Event = field(default_factory=asyncio.Event)
    inference_attempts: int = 0
    job_id: UUID = field(default_factory=uuid4)
    call_id: UUID = field(default_factory=uuid4)
    artifact_id: UUID = field(default_factory=uuid4)
    published: UUID | None = None
    failure_code: str | None = None
    cleanup_attempted: bool = False

    def processing_activities(self, operation: DirectOperation) -> list[Callable]:
        @activity.defn(name=ActivityName.START_PROCESSING)
        async def start(job_id: UUID) -> ProcessingStatus:
            assert job_id == self.job_id
            return self.status

        @activity.defn(name=ActivityName.FAIL_PROCESSING)
        async def fail(job_id: UUID, code: str) -> ProcessingStatus:
            assert job_id == self.job_id
            self.failure_code = code
            self.status = ProcessingStatus.FAILED
            return self.status

        @activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
        async def request_cancel(job_id: UUID) -> ProcessingStatus:
            assert job_id == self.job_id
            self.status = ProcessingStatus.CANCELLING
            return self.status

        @activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
        async def confirm_cancel(job_id: UUID) -> ProcessingStatus:
            assert job_id == self.job_id
            self.status = ProcessingStatus.CANCELLED
            return self.status

        @activity.defn(name=ActivityName.BUILD_OCR_TASK)
        async def build_ocr_task(job_id: UUID) -> OcrTask:
            assert job_id == self.job_id
            key = f"assets/{job_id}/img.png"
            return OcrTask(
                target=InferenceTarget(
                    job_id=job_id,
                    step="recognize",
                    model=ModelRef(provider="rapidocr", id="m1"),
                    source_key=key,
                ),
                source=RawImageSource(ref=StoredObjectRef(key=key)),
                languages=("ru",),
            )

        @activity.defn(name=ActivityName.BUILD_VISION_TASK)
        async def build_vision_task(job_id: UUID) -> VisionTask:
            assert job_id == self.job_id
            key = f"assets/{job_id}/img.png"
            return VisionTask(
                target=InferenceTarget(
                    job_id=job_id,
                    step="analyze",
                    model=ModelRef(provider="aitunnel", id="m1"),
                    source_key=key,
                ),
                source=RawImageSource(ref=StoredObjectRef(key=key)),
                language="ru",
                prompt_version="v1",
                prompt="Describe",
                max_output_tokens=256,
                max_image_side=1280,
            )

        @activity.defn(name=operation.finalize)
        async def finalize(request: FinalizeInferenceInput) -> dict[str, object]:
            assert request.job_id == self.job_id and request.result_ref.call_id == self.call_id
            return {"ok": True}

        @activity.defn(name=ActivityName.STAGE_ARTIFACT)
        async def stage(request: StageArtifactInput) -> UUID:
            assert request.job_id == self.job_id
            return self.artifact_id

        @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
        async def complete(request: CompleteProcessingInput) -> None:
            assert request.job_id == self.job_id
            if self.retry_publication and activity.info().attempt == 1:
                raise ApplicationError("publication temporarily unavailable")
            assert self.status is ProcessingStatus.RUNNING
            self.published = request.artifacts[0].asset_id
            self.status = ProcessingStatus.SUCCEEDED

        builder = build_ocr_task if operation.workflow is OcrWorkflow else build_vision_task
        return [start, fail, request_cancel, confirm_cancel, builder, finalize, stage, complete]

    def compute_activities(self) -> list[Callable]:
        async def _infer(step: str, job_id: UUID) -> tuple[TaskOutcome, ...]:
            assert job_id == self.job_id
            self.inference_attempts += 1
            self.started_inference.set()
            if self.inference_fails:
                return (TaskOutcome(step=step, error_kind="permanent", error_code="ModelRejected"),)
            while self.block_inference:
                activity.heartbeat()
                await asyncio.sleep(0.1)
            return (
                TaskOutcome(
                    step=step,
                    ref=InferenceResultRef(call_id=self.call_id, object_key=f"processing/{job_id}/resp.json"),
                ),
            )

        @activity.defn(name=ActivityName.EXECUTE_OCR_BATCH)
        async def ocr_batch(tasks: tuple[OcrTask, ...]) -> tuple[TaskOutcome, ...]:
            return await _infer(tasks[0].target.step, tasks[0].target.job_id)

        @activity.defn(name=ActivityName.EXECUTE_VISION_BATCH)
        async def vision_batch(tasks: tuple[VisionTask, ...]) -> tuple[TaskOutcome, ...]:
            return await _infer(tasks[0].target.step, tasks[0].target.job_id)

        return [ocr_batch, vision_batch]

    def storage_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            assert job_id == self.job_id
            self.cleanup_attempted = True
            if self.fail_cleanup:
                raise ApplicationError("storage unavailable", non_retryable=True)

        return [purge]

    def core_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_target(asset_id: UUID) -> ScanTarget | None:
            assert asset_id == self.artifact_id
            return None

        return [resolve_target]


@asynccontextmanager
async def _workers(
    env: WorkflowEnvironment,
    operation: DirectOperation,
    lifecycle: Lifecycle,
) -> AsyncIterator[None]:
    async with (
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[operation.workflow],
            activities=lifecycle.processing_activities(operation),
        ),
        Worker(env.client, task_queue=CORE_QUEUE, activities=lifecycle.core_activities()),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=lifecycle.storage_activities()),
        Worker(
            env.client,
            task_queue=operation.compute_queue,
            activities=lifecycle.compute_activities(),
            max_heartbeat_throttle_interval=timedelta(seconds=1),
        ),
    ):
        yield


@pytest.mark.parametrize("operation", DIRECT_OPERATIONS)
@pytest.mark.parametrize("fault", ["none", "publication", "cleanup"])
async def test_direct_workflow_reaches_success(
    direct_env: WorkflowEnvironment,
    operation: DirectOperation,
    fault: str,
) -> None:
    lifecycle = Lifecycle(retry_publication=fault == "publication", fail_cleanup=fault == "cleanup")

    async with _workers(direct_env, operation, lifecycle):
        handle = await direct_env.client.start_workflow(
            operation.workflow.run,
            lifecycle.job_id,
            id=f"processing:{lifecycle.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )
        await handle.result()

    assert lifecycle.status is ProcessingStatus.SUCCEEDED
    assert lifecycle.published == lifecycle.artifact_id
    assert lifecycle.cleanup_attempted
    assert lifecycle.failure_code is None


@pytest.mark.resilience
@pytest.mark.parametrize("operation", DIRECT_OPERATIONS)
async def test_direct_workflow_resumes_on_replacement_worker(
    direct_env: WorkflowEnvironment,
    operation: DirectOperation,
) -> None:
    lifecycle = Lifecycle(block_inference=True)
    client = direct_env.client

    async with (
        Worker(client, task_queue=CORE_QUEUE, activities=lifecycle.core_activities()),
        Worker(client, task_queue=STORAGE_QUEUE, activities=lifecycle.storage_activities()),
        Worker(client, task_queue=operation.compute_queue, activities=lifecycle.compute_activities()),
    ):
        try:
            async with Worker(
                client,
                task_queue=PROCESSING_TASK_QUEUE,
                workflows=[operation.workflow],
                activities=lifecycle.processing_activities(operation),
                max_cached_workflows=0,
            ):
                handle = await client.start_workflow(
                    operation.workflow.run,
                    lifecycle.job_id,
                    id=f"processing:{lifecycle.job_id}",
                    task_queue=PROCESSING_TASK_QUEUE,
                )
                await asyncio.wait_for(lifecycle.started_inference.wait(), timeout=20)
        finally:
            lifecycle.block_inference = False
        async with Worker(
            client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[operation.workflow],
            activities=lifecycle.processing_activities(operation),
            max_cached_workflows=0,
        ):
            await asyncio.wait_for(handle.result(), timeout=30)

    assert lifecycle.status is ProcessingStatus.SUCCEEDED
    assert lifecycle.published == lifecycle.artifact_id
    assert lifecycle.failure_code is None
    assert lifecycle.inference_attempts == 1


@pytest.mark.parametrize("operation", DIRECT_OPERATIONS)
async def test_direct_inference_failure_prevents_publication(
    direct_env: WorkflowEnvironment,
    operation: DirectOperation,
) -> None:
    lifecycle = Lifecycle(inference_fails=True)

    async with _workers(direct_env, operation, lifecycle):
        with pytest.raises(WorkflowFailureError):
            await direct_env.client.execute_workflow(
                operation.workflow.run,
                lifecycle.job_id,
                id=f"processing:{lifecycle.job_id}",
                task_queue=PROCESSING_TASK_QUEUE,
            )

    assert lifecycle.status is ProcessingStatus.FAILED
    assert lifecycle.failure_code == "ModelRejected"
    assert lifecycle.published is None
    assert lifecycle.cleanup_attempted


@pytest.mark.parametrize("operation", DIRECT_OPERATIONS)
@pytest.mark.parametrize("in_flight", [False, True], ids=["before-inference", "in-flight"])
async def test_direct_workflow_cancellation_prevents_publication(
    direct_env: WorkflowEnvironment,
    operation: DirectOperation,
    in_flight: bool,
) -> None:
    status = ProcessingStatus.RUNNING if in_flight else ProcessingStatus.CANCELLING
    lifecycle = Lifecycle(status=status, block_inference=in_flight)

    async with _workers(direct_env, operation, lifecycle):
        handle = await direct_env.client.start_workflow(
            operation.workflow.run,
            lifecycle.job_id,
            id=f"processing:{lifecycle.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )
        if in_flight:
            await asyncio.wait_for(lifecycle.started_inference.wait(), timeout=20)
            await handle.cancel()
            with pytest.raises(WorkflowFailureError) as error:
                await handle.result()
            assert is_cancelled_exception(error.value.cause)
        else:
            await handle.result()

    assert lifecycle.started_inference.is_set() is in_flight
    assert lifecycle.status is ProcessingStatus.CANCELLED
    assert lifecycle.published is None
    assert lifecycle.cleanup_attempted
