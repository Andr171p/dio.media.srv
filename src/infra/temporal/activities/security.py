from datetime import UTC, datetime
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found
from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.ingestion.dtos import ScanTarget
from src.application.security import commands
from src.application.security.exceptions import ScannerLimitExceededError
from src.domain.assets import Asset, AssetStatus
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.infra.temporal.contracts import ApplySecurityReportInput, ScanOutcome
from src.infra.temporal.dependencies.media import get_media_deps, scanner, security_policy, session_factory, storage
from src.infra.temporal.names import ActivityName

from .utils import heartbeat_every


@activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
async def resolve_scan_target(asset_id: UUID) -> ScanTarget | None:
    """Возвращает цель сканирования для ``QUARANTINED`` asset либо ``None``, если уже ``READY``."""

    deps = get_media_deps()

    async with session_factory() as uow:
        asset = await get_or_raise_not_found(deps.asset_repository(uow).read, asset_id, Asset)

        if asset.status is AssetStatus.READY:
            return None

        if asset.status is not AssetStatus.QUARANTINED:
            raise ApplicationError(
                f"Asset {asset_id} is not ready for security publication (status={asset.status.value}).",
                type="AssetNotQuarantined",
                non_retryable=True,
            )

        if asset.blob is None or asset.meta is None:
            raise ApplicationError(
                f"Asset {asset_id} is missing blob or metadata.",
                type="AssetIncomplete",
                non_retryable=True,
            )

        return ScanTarget(asset_id=asset.id, blob=asset.blob, size_bytes=asset.meta.size_bytes)


@activity.defn(name=ActivityName.SCAN_ASSET)
async def scan(target: ScanTarget) -> ScanOutcome:
    deps = get_media_deps()

    async with session_factory() as uow:
        asset = await get_or_raise_not_found(deps.asset_repository(uow).read, target.asset_id, Asset)

        if asset.status is not AssetStatus.QUARANTINED:
            return ScanOutcome()

        if asset.blob != target.blob:
            raise ApplicationError(
                "Scan target does not match asset content.",
                type="IngestionInvariantViolation",
                non_retryable=True,
            )

        try:
            async with heartbeat_every():
                report = await commands.scan_blob(
                    target,
                    storage=storage,
                    scanner=scanner,
                    policy_version=security_policy.version,
                )
        except ScannerLimitExceededError:
            report = SecurityReport(
                blob=target.blob,
                verdict=SecurityVerdict.UNSCANNABLE,
                scanner="clamav",
                scanner_version="not-observed",
                policy_version=security_policy.version,
                scanned_at=datetime.now(UTC),
            )

        return ScanOutcome(report=report)


@activity.defn(name=ActivityName.APPLY_SECURITY_REPORT)
async def apply_report(request: ApplySecurityReportInput) -> None:
    deps = get_media_deps()

    async with session_factory() as uow:
        await commands.apply_security_report(
            request.asset_id,
            request.report,
            policy=security_policy,
            asset_repository=deps.asset_repository(uow),
            outbox=deps.outbox(uow),
            uow=uow,
        )
