"""OcrWorkflow orchestration с fake activities на реальных task queues.

Гарантии: happy path, terminal skip, recognition fail → FAILED, 429 retry (attempt+1), cancel без publish.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from ddf.application.storage import StoredObjectRef
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.images.dtos import RawImageSource
from src.application.inference import InferenceResultRef, InferenceTarget, ModelRef
from src.application.ingestion.dtos import ScanTarget
from src.application.ocr.dtos import OcrTask
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.vo import BlobRef
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    ApplySecurityReportInput,
    CompleteProcessingInput,
    FinalizeInferenceInput,
    ScanOutcome,
    StageArtifactInput,
    TaskOutcome,
)
from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_CLOUD_TASK_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
    STORAGE_QUEUE,
)
from src.infra.temporal.workflows.ocr import OcrWorkflow

pytestmark = pytest.mark.integration


class OcrFakes:
    def __init__(
        self,
        *,
        start_status: ProcessingStatus = ProcessingStatus.RUNNING,
        provider: str = "rapidocr",
        fail_recognize: bool = False,
        rate_limit_once: bool = False,
        asset_already_ready: bool = False,
    ) -> None:
        self.job_id = uuid4()
        self.start_status = start_status
        self.provider = provider
        self.fail_recognize = fail_recognize
        self.rate_limit_once = rate_limit_once
        self.asset_already_ready = asset_already_ready
        self.asset_id = uuid4()
        self.call_id = uuid4()

        self.start_calls: list[UUID] = []
        self.build_task_calls: list[UUID] = []
        self.recognize_calls: list[tuple[UUID, int]] = []
        self.finalize_calls: list[tuple[UUID, UUID]] = []
        self.stage_calls: list[UUID] = []
        self.resolve_calls: list[UUID] = []
        self.scan_calls: list[ScanTarget] = []
        self.apply_calls: list[ApplySecurityReportInput] = []
        self.publish_calls: list[tuple[UUID, UUID]] = []
        self.purge_calls: list[UUID] = []
        self.confirm_calls: list[UUID] = []
        self.fail_calls: list[tuple[UUID, str]] = []

    def activities(self) -> tuple[list, list, list, list, list, list]:
        fakes = self

        @activity.defn(name=ActivityName.START_PROCESSING)
        async def start_processing(job_id: UUID) -> ProcessingStatus:
            fakes.start_calls.append(job_id)
            return fakes.start_status

        @activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
        async def confirm_cancellation(job_id: UUID) -> ProcessingStatus:
            fakes.confirm_calls.append(job_id)
            return ProcessingStatus.CANCELLED

        @activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
        async def request_cancellation(job_id: UUID) -> ProcessingStatus:
            return ProcessingStatus.CANCELLED

        @activity.defn(name=ActivityName.FAIL_PROCESSING)
        async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
            fakes.fail_calls.append((job_id, failure_code))
            return ProcessingStatus.FAILED

        @activity.defn(name=ActivityName.BUILD_OCR_TASK)
        async def build_task(job_id: UUID) -> OcrTask:
            fakes.build_task_calls.append(job_id)
            source_key = f"assets/{job_id}/input.png"
            return OcrTask(
                target=InferenceTarget(
                    job_id=job_id,
                    step="recognize",
                    model=ModelRef(provider=fakes.provider, id="test-model"),
                    source_key=source_key,
                ),
                source=RawImageSource(ref=StoredObjectRef(key=source_key)),
                languages=("en", "ru"),
            )

        @activity.defn(name=ActivityName.EXECUTE_OCR_BATCH)
        async def execute_batch(tasks: tuple[OcrTask, ...]) -> tuple[TaskOutcome, ...]:
            outcomes: list[TaskOutcome] = []
            for task in tasks:
                fakes.recognize_calls.append((task.target.job_id, task.target.attempt))
                if fakes.fail_recognize:
                    outcomes.append(
                        TaskOutcome(step=task.target.step, error_kind="permanent", error_code="ProviderUnavailable")
                    )
                elif fakes.rate_limit_once and task.target.attempt == 1:
                    outcomes.append(
                        TaskOutcome(
                            step=task.target.step,
                            error_kind="retryable",
                            error_code="rate_limited",
                            retry_after_seconds=0.5,
                        )
                    )
                else:
                    outcomes.append(
                        TaskOutcome(
                            step=task.target.step,
                            ref=InferenceResultRef(
                                call_id=fakes.call_id,
                                object_key=f"processing/{task.target.job_id}/inference/{fakes.call_id}/response.json",
                            ),
                        )
                    )
            return tuple(outcomes)

        @activity.defn(name=ActivityName.FINALIZE_OCR)
        async def finalize(request: FinalizeInferenceInput) -> dict[str, object]:
            fakes.finalize_calls.append((request.job_id, request.result_ref.call_id))
            return {"text": "ok", "width": 100, "height": 50, "lines": []}

        @activity.defn(name=ActivityName.STAGE_ARTIFACT)
        async def stage(request: StageArtifactInput) -> UUID:
            fakes.stage_calls.append(request.job_id)
            return fakes.asset_id

        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_scan_target(asset_id: UUID) -> ScanTarget | None:
            fakes.resolve_calls.append(asset_id)
            if fakes.asset_already_ready:
                return None
            return ScanTarget(
                asset_id=asset_id,
                blob=BlobRef(storage_id="primary", key=f"assets/{asset_id}/ocr.json"),
                size_bytes=128,
            )

        @activity.defn(name=ActivityName.SCAN_ASSET)
        async def scan_asset(target: ScanTarget) -> ScanOutcome:
            fakes.scan_calls.append(target)
            now = datetime.now(UTC)
            return ScanOutcome(
                report=SecurityReport(
                    blob=target.blob,
                    verdict=SecurityVerdict.CLEAN,
                    scanner="clamav",
                    scanner_version="1.4.2",
                    policy_version="v1",
                    scanned_at=now,
                    signature_database_at=now - timedelta(hours=1),
                    scanned_bytes=target.size_bytes,
                    sha256="a" * 64,
                ),
            )

        @activity.defn(name=ActivityName.APPLY_SECURITY_REPORT)
        async def apply_report(request: ApplySecurityReportInput) -> None:
            fakes.apply_calls.append(request)

        @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
        async def complete(request: CompleteProcessingInput) -> None:
            for item in request.artifacts:
                fakes.publish_calls.append((request.job_id, item.asset_id))

        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            fakes.purge_calls.append(job_id)

        processing = [
            start_processing,
            confirm_cancellation,
            request_cancellation,
            fail_processing,
            build_task,
            finalize,
            stage,
            complete,
        ]
        ocr = [execute_batch]
        core = [resolve_scan_target, apply_report]
        security = [scan_asset]
        storage = [purge]
        return processing, ocr, ocr, core, security, storage


async def _execute(fakes: OcrFakes) -> None:
    processing, ocr_local, ocr_cloud, core, security, storage = fakes.activities()
    _, start_queue = WORKFLOW_ROUTES["ocr"]

    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        Worker(env.client, task_queue=PROCESSING_TASK_QUEUE, activities=processing, workflows=[OcrWorkflow]),
        Worker(env.client, task_queue=OCR_LOCAL_TASK_QUEUE, activities=ocr_local),
        Worker(env.client, task_queue=OCR_CLOUD_TASK_QUEUE, activities=ocr_cloud),
        Worker(env.client, task_queue=CORE_QUEUE, activities=core),
        Worker(env.client, task_queue=SECURITY_QUEUE, activities=security),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=storage),
    ):
        await env.client.execute_workflow(
            OcrWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=start_queue,
        )


@pytest.mark.asyncio
async def test_cancelling_job_skips_recognition() -> None:
    fakes = OcrFakes(start_status=ProcessingStatus.CANCELLING)

    await _execute(fakes)

    assert fakes.confirm_calls == [fakes.job_id]
    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == [fakes.job_id]


@pytest.mark.asyncio
async def test_terminal_job_does_not_recognize() -> None:
    fakes = OcrFakes(start_status=ProcessingStatus.SUCCEEDED)

    await _execute(fakes)

    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == []


@pytest.mark.asyncio
async def test_happy_path_publishes_after_security() -> None:
    fakes = OcrFakes(provider="rapidocr")

    await _execute(fakes)

    assert fakes.build_task_calls == [fakes.job_id]
    assert fakes.recognize_calls == [(fakes.job_id, 1)]
    assert fakes.finalize_calls == [(fakes.job_id, fakes.call_id)]
    assert fakes.stage_calls == [fakes.job_id]
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.fail_calls == []


@pytest.mark.asyncio
async def test_cloud_provider_retries_rate_limit_with_incremented_attempt() -> None:
    fakes = OcrFakes(provider="yandex_cloud", rate_limit_once=True)

    await _execute(fakes)

    assert fakes.recognize_calls == [(fakes.job_id, 1), (fakes.job_id, 2)]
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]


@pytest.mark.asyncio
async def test_recognition_failure_fails_job() -> None:
    fakes = OcrFakes(fail_recognize=True)

    with pytest.raises(WorkflowFailureError):
        await _execute(fakes)

    assert fakes.fail_calls == [(fakes.job_id, "ProviderUnavailable")]
    assert fakes.publish_calls == []
    assert fakes.purge_calls == [fakes.job_id]
