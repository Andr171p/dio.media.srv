"""OCR and Vision honor the same terminal lifecycle across retries and cancellation."""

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
from src.domain.processing import ProcessingStatus
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import CORE_QUEUE, OCR_LOCAL_TASK_QUEUE, PROCESSING_TASK_QUEUE, VISION_TASK_QUEUE
from src.infra.temporal.workflows.ocr import OcrWorkflow
from src.infra.temporal.workflows.vision import VisionWorkflow

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class DirectOperation:
    workflow: type[OcrWorkflow] | type[VisionWorkflow]
    queue: str
    inference: str
    finalize: str
    stage: str
    publish: str


DIRECT_OPERATIONS = [
    pytest.param(
        DirectOperation(
            OcrWorkflow,
            OCR_LOCAL_TASK_QUEUE,
            ActivityName.RECOGNIZE_IMAGE,
            ActivityName.FINALIZE_OCR,
            ActivityName.STAGE_OCR,
            ActivityName.PUBLISH_OCR,
        ),
        id="ocr",
    ),
    pytest.param(
        DirectOperation(
            VisionWorkflow,
            VISION_TASK_QUEUE,
            ActivityName.ANALYZE_IMAGE,
            ActivityName.FINALIZE_VISION,
            ActivityName.STAGE_VISION,
            ActivityName.PUBLISH_VISION,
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

    def processing_activities(self) -> list[Callable]:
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

        return [start, fail, request_cancel, confirm_cancel]

    def operation_activities(self, operation: DirectOperation) -> list[Callable]:
        async def infer(job_id: UUID) -> UUID:
            assert job_id == self.job_id
            self.inference_attempts += 1
            self.started_inference.set()
            if self.inference_fails:
                raise ApplicationError("model rejected", type="ModelRejected", non_retryable=True)
            while self.block_inference:
                activity.heartbeat()
                await asyncio.sleep(0.1)
            return self.call_id

        @activity.defn(name=ActivityName.RECOGNIZE_IMAGE)
        async def recognize(job_id: UUID, attempt: int) -> UUID:
            return await infer(job_id)

        @activity.defn(name=ActivityName.ANALYZE_IMAGE)
        async def analyze(job_id: UUID) -> UUID:
            return await infer(job_id)

        @activity.defn(name=operation.finalize)
        async def finalize(job_id: UUID, call_id: UUID) -> None:
            assert job_id == self.job_id and call_id == self.call_id

        @activity.defn(name=operation.stage)
        async def stage(job_id: UUID) -> UUID:
            assert job_id == self.job_id
            return self.artifact_id

        @activity.defn(name=operation.publish)
        async def publish(job_id: UUID, artifact_id: UUID) -> None:
            assert job_id == self.job_id
            if self.retry_publication and activity.info().attempt == 1:
                raise ApplicationError("publication temporarily unavailable")
            assert self.status is ProcessingStatus.RUNNING
            self.published = artifact_id
            self.status = ProcessingStatus.SUCCEEDED

        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            assert job_id == self.job_id
            self.cleanup_attempted = True
            if self.fail_cleanup:
                raise ApplicationError("storage unavailable", non_retryable=True)

        @activity.defn(name=ActivityName.RESOLVE_OCR_PROVIDER)
        async def resolve_provider(job_id: UUID) -> str:
            assert job_id == self.job_id
            return "rapidocr"

        activities = [finalize, stage, publish, purge]
        if operation.workflow is OcrWorkflow:
            activities.extend((resolve_provider, recognize))
        else:
            activities.append(analyze)
        return activities

    def core_activities(self) -> list[Callable]:
        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_target(asset_id: UUID) -> ScanTarget | None:
            assert asset_id == self.artifact_id
            return None  # The staged artifact is already ready.

        return [resolve_target]


@asynccontextmanager
async def _workers(
    env: WorkflowEnvironment,
    operation: DirectOperation,
    lifecycle: Lifecycle,
) -> AsyncIterator[None]:
    async with (
        Worker(env.client, task_queue=PROCESSING_TASK_QUEUE, activities=lifecycle.processing_activities()),
        Worker(env.client, task_queue=CORE_QUEUE, activities=lifecycle.core_activities()),
        Worker(
            env.client,
            task_queue=operation.queue,
            workflows=[operation.workflow],
            activities=lifecycle.operation_activities(operation),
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
            task_queue=operation.queue,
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
        Worker(client, task_queue=PROCESSING_TASK_QUEUE, activities=lifecycle.processing_activities()),
        Worker(client, task_queue=CORE_QUEUE, activities=lifecycle.core_activities()),
        Worker(client, task_queue=operation.queue, activities=lifecycle.operation_activities(operation)),
    ):
        try:
            async with Worker(
                client,
                task_queue=operation.queue,
                workflows=[operation.workflow],
                max_cached_workflows=0,
            ):
                handle = await client.start_workflow(
                    operation.workflow.run,
                    lifecycle.job_id,
                    id=f"processing:{lifecycle.job_id}",
                    task_queue=operation.queue,
                )
                await asyncio.wait_for(lifecycle.started_inference.wait(), timeout=20)
        finally:
            lifecycle.block_inference = False
        async with Worker(
            client,
            task_queue=operation.queue,
            workflows=[operation.workflow],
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
                task_queue=operation.queue,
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
            task_queue=operation.queue,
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
