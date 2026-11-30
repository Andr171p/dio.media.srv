from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.deletion.dtos import DeletionPlan
from src.application.ingestion.dtos import FinalizedUpload, ScanTarget
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.vo import BlobRef
from src.infra.temporal.contracts import (
    AcceptanceResult,
    ApplySecurityReportInput,
    FinalizationResult,
    IngestionFailure,
    IngestionInput,
    ScanOutcome,
)
from src.infra.temporal.names import ActivityName


def build_clean_report(*, blob: BlobRef, size_bytes: int = 1024) -> SecurityReport:
    now = datetime.now(UTC)
    return SecurityReport(
        blob=blob,
        verdict=SecurityVerdict.CLEAN,
        scanner="clamav",
        scanner_version="1.4.2",
        policy_version="v1",
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=size_bytes,
        sha256="a" * 64,
    )


@dataclass
class IngestionFakes:
    upload_id: UUID = field(default_factory=uuid4)
    asset_id: UUID = field(default_factory=uuid4)
    blob: BlobRef = field(default_factory=lambda: BlobRef("primary", "quarantine/test.bin", "v1"))
    size_bytes: int = 1024

    finalize_result: FinalizationResult | None = None
    finalize_errors: list[BaseException] = field(default_factory=list)
    accept_result: AcceptanceResult | None = None
    scan_result: ScanOutcome | None = None
    apply_error: BaseException | None = None
    hang_on: str | None = None

    finalize_calls: list[IngestionInput] = field(default_factory=list)
    accept_calls: list[FinalizedUpload] = field(default_factory=list)
    scan_calls: list[ScanTarget] = field(default_factory=list)
    apply_calls: list[ApplySecurityReportInput] = field(default_factory=list)
    failure_calls: list[IngestionFailure] = field(default_factory=list)

    _release: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        if self.finalize_result is None:
            self.finalize_result = FinalizationResult(
                upload=FinalizedUpload(
                    upload_id=self.upload_id,
                    blob=self.blob,
                    size_bytes=self.size_bytes,
                ),
            )
        if self.accept_result is None:
            self.accept_result = AcceptanceResult(
                target=ScanTarget(
                    asset_id=self.asset_id,
                    blob=self.blob,
                    size_bytes=self.size_bytes,
                ),
            )
        if self.scan_result is None:
            self.scan_result = ScanOutcome(report=build_clean_report(blob=self.blob, size_bytes=self.size_bytes))

    def release(self) -> None:
        self._release.set()

    async def _maybe_hang(self, name: str) -> None:
        if self.hang_on == name:
            await self._release.wait()

    def activities(self) -> list:
        fakes = self

        @activity.defn(name=ActivityName.FINALIZE_UPLOAD)
        async def finalize(request: IngestionInput) -> FinalizationResult:
            fakes.finalize_calls.append(request)
            await fakes._maybe_hang("finalize")
            if fakes.finalize_errors:
                raise fakes.finalize_errors.pop(0)
            assert fakes.finalize_result is not None
            return fakes.finalize_result

        @activity.defn(name=ActivityName.ACCEPT_UPLOAD)
        async def accept(request: FinalizedUpload) -> AcceptanceResult:
            fakes.accept_calls.append(request)
            await fakes._maybe_hang("accept")
            assert fakes.accept_result is not None
            return fakes.accept_result

        @activity.defn(name=ActivityName.SCAN_ASSET)
        async def scan(target: ScanTarget) -> ScanOutcome:
            fakes.scan_calls.append(target)
            await fakes._maybe_hang("scan")
            assert fakes.scan_result is not None
            return fakes.scan_result

        @activity.defn(name=ActivityName.APPLY_SECURITY_REPORT)
        async def apply(request: ApplySecurityReportInput) -> None:
            fakes.apply_calls.append(request)
            await fakes._maybe_hang("apply")
            if fakes.apply_error is not None:
                raise fakes.apply_error

        @activity.defn(name=ActivityName.RECORD_INGESTION_FAILURE)
        async def record_failure(failure: IngestionFailure) -> None:
            fakes.failure_calls.append(failure)

        return [finalize, accept, scan, apply, record_failure]


@dataclass
class DeletionFakes:
    asset_id: UUID = field(default_factory=uuid4)
    plan: DeletionPlan | None = None
    prepare_error: BaseException | None = None
    delete_errors: list[BaseException] = field(default_factory=list)
    complete_error: BaseException | None = None
    hang_on: str | None = None

    prepare_calls: list[UUID] = field(default_factory=list)
    delete_calls: list[DeletionPlan] = field(default_factory=list)
    complete_calls: list[UUID] = field(default_factory=list)
    _release: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        if self.plan is None:
            self.plan = DeletionPlan(
                asset_id=self.asset_id,
                cleanup_not_before=datetime.now(UTC) - timedelta(minutes=1),
                storage_keys=("quarantine/test.bin",),
            )

    def release(self) -> None:
        self._release.set()

    async def _maybe_hang(self, name: str) -> None:
        if self.hang_on == name:
            await self._release.wait()

    def activities(self) -> list:
        fakes = self

        @activity.defn(name=ActivityName.PREPARE_DELETION)
        async def prepare(asset_id: UUID) -> DeletionPlan:
            fakes.prepare_calls.append(asset_id)
            await fakes._maybe_hang("prepare")
            if fakes.prepare_error is not None:
                raise fakes.prepare_error
            assert fakes.plan is not None
            return fakes.plan

        @activity.defn(name=ActivityName.DELETE_OBJECTS)
        async def delete_objects(plan: DeletionPlan) -> None:
            fakes.delete_calls.append(plan)
            await fakes._maybe_hang("delete")
            if fakes.delete_errors:
                raise fakes.delete_errors.pop(0)

        @activity.defn(name=ActivityName.COMPLETE_DELETION)
        async def complete(asset_id: UUID) -> None:
            fakes.complete_calls.append(asset_id)
            await fakes._maybe_hang("complete")
            if fakes.complete_error is not None:
                raise fakes.complete_error

        return [prepare, delete_objects, complete]


@dataclass
class ExpirationFakes:
    results: list[int] = field(default_factory=lambda: [0])
    errors: list[BaseException] = field(default_factory=list)
    calls: list[int] = field(default_factory=list)

    def activities(self) -> list:
        fakes = self

        @activity.defn(name=ActivityName.EXPIRE_UPLOADS)
        async def expire_uploads(limit: int) -> int:
            fakes.calls.append(limit)
            if fakes.errors:
                raise fakes.errors.pop(0)
            if not fakes.results:
                return 0
            return fakes.results.pop(0)

        return [expire_uploads]


def retryable_storage_error(message: str = "storage unavailable") -> ApplicationError:
    return ApplicationError(message, type="StorageUnavailable", non_retryable=False)


def non_retryable_finalization_error(message: str = "size mismatch") -> ApplicationError:
    return ApplicationError(message, type="UploadSizeMismatch", non_retryable=True)
