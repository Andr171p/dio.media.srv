"""OcrWorkflow orchestration с fake activities на реальных task queues.

Гарантии: happy path, terminal skip, recognition fail → FAILED, cancel без publish.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from src.application.ingestion.dtos import ScanTarget
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.vo import BlobRef
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import ApplySecurityReportInput, ScanOutcome
from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_CLOUD_TASK_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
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
        asset_already_ready: bool = False,
    ) -> None:
        self.job_id = uuid4()
        self.start_status = start_status
        self.provider = provider
        self.fail_recognize = fail_recognize
        self.asset_already_ready = asset_already_ready
        self.asset_id = uuid4()
        self.call_id = uuid4()

        self.start_calls: list[UUID] = []
        self.resolve_provider_calls: list[UUID] = []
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

    def activities(self) -> tuple[list, list, list, list, list]:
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

        @activity.defn(name=ActivityName.RESOLVE_OCR_PROVIDER)
        async def resolve_provider(job_id: UUID) -> str:
            fakes.resolve_provider_calls.append(job_id)
            return fakes.provider

        @activity.defn(name=ActivityName.RECOGNIZE_IMAGE)
        async def recognize(job_id: UUID, attempt: int = 1) -> UUID:
            fakes.recognize_calls.append((job_id, attempt))
            if fakes.fail_recognize:
                raise ApplicationError("provider down", type="ProviderUnavailable", non_retryable=True)
            return fakes.call_id

        @activity.defn(name=ActivityName.FINALIZE_OCR)
        async def finalize(job_id: UUID, call_id: UUID) -> str:
            fakes.finalize_calls.append((job_id, call_id))
            return f"processing/{job_id}/result/ocr.json"

        @activity.defn(name=ActivityName.STAGE_OCR)
        async def stage(job_id: UUID) -> UUID:
            fakes.stage_calls.append(job_id)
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

        @activity.defn(name=ActivityName.PUBLISH_OCR)
        async def publish(job_id: UUID, asset_id: UUID) -> None:
            fakes.publish_calls.append((job_id, asset_id))

        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            fakes.purge_calls.append(job_id)

        processing = [start_processing, confirm_cancellation, request_cancellation, fail_processing]
        ocr = [resolve_provider, recognize, finalize, stage, publish, purge]
        core = [resolve_scan_target, apply_report]
        security = [scan_asset]
        return processing, ocr, ocr, core, security


async def _execute(env, fakes: OcrFakes) -> None:
    processing, ocr_local, ocr_cloud, core, security = fakes.activities()
    _, start_queue = WORKFLOW_ROUTES["ocr"]

    async with (
        Worker(env.client, task_queue=PROCESSING_TASK_QUEUE, activities=processing),
        Worker(env.client, task_queue=OCR_LOCAL_TASK_QUEUE, activities=ocr_local, workflows=[OcrWorkflow]),
        Worker(env.client, task_queue=OCR_CLOUD_TASK_QUEUE, activities=ocr_cloud),
        Worker(env.client, task_queue=CORE_QUEUE, activities=core),
        Worker(env.client, task_queue=SECURITY_QUEUE, activities=security),
    ):
        await env.client.execute_workflow(
            OcrWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=start_queue,
        )


@pytest.mark.asyncio
async def test_cancelling_job_skips_recognition(temporal_env) -> None:
    fakes = OcrFakes(start_status=ProcessingStatus.CANCELLING)

    await _execute(temporal_env, fakes)

    assert fakes.confirm_calls == [fakes.job_id]
    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == [fakes.job_id]


@pytest.mark.asyncio
async def test_terminal_job_does_not_recognize(temporal_env) -> None:
    fakes = OcrFakes(start_status=ProcessingStatus.SUCCEEDED)

    await _execute(temporal_env, fakes)

    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == []


@pytest.mark.asyncio
async def test_happy_path_publishes_after_security(temporal_env) -> None:
    fakes = OcrFakes(provider="rapidocr")

    await _execute(temporal_env, fakes)

    assert fakes.resolve_provider_calls == [fakes.job_id]
    assert fakes.recognize_calls == [(fakes.job_id, 1)]
    assert fakes.finalize_calls == [(fakes.job_id, fakes.call_id)]
    assert fakes.stage_calls == [fakes.job_id]
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.fail_calls == []


@pytest.mark.asyncio
async def test_cloud_provider_still_completes(temporal_env) -> None:
    fakes = OcrFakes(provider="yandex_cloud")

    await _execute(temporal_env, fakes)

    assert fakes.recognize_calls == [(fakes.job_id, 1)]
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]


@pytest.mark.asyncio
async def test_recognition_failure_fails_job(temporal_env) -> None:
    fakes = OcrFakes(fail_recognize=True)

    with pytest.raises(WorkflowFailureError):
        await _execute(temporal_env, fakes)

    assert fakes.fail_calls
    assert fakes.fail_calls[0][0] == fakes.job_id
    assert fakes.publish_calls == []
    assert fakes.purge_calls == [fakes.job_id]
