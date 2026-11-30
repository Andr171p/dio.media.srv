import hashlib
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.storage import ObjectStorage
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets import AssetRepository
from src.application.ingestion import ScanTarget
from src.domain.assets import Asset, AssetStatus
from src.domain.assets.security import SecurityReport, SecurityVerdict

from .config import SecurityPolicyConfig
from .exceptions import SecurityPolicyChangedError, SecurityReportConflictError, SecurityReportInvalidError
from .policies import ensure_publishable
from .scanner import MalwareScanner


async def scan_blob(
    target: ScanTarget,
    *,
    storage: ObjectStorage,
    scanner: MalwareScanner,
    policy_version: str,
) -> SecurityReport:
    digest = hashlib.sha256()

    async with aclosing(storage.download_stream(target.blob.key, version_id=target.blob.version_id)) as source:

        async def hashed_stream() -> AsyncGenerator[bytes]:
            async for chunk in source:
                digest.update(chunk)
                yield chunk

        async with aclosing(hashed_stream()) as stream:
            result = await scanner.scan(stream, size_bytes=target.size_bytes)

    return SecurityReport(
        blob=target.blob,
        verdict=result.verdict,
        scanner=result.scanner,
        scanner_version=result.scanner_version,
        policy_version=policy_version,
        scanned_at=datetime.now(UTC),
        signature_database_at=result.signature_database_at,
        scanned_bytes=result.scanned_bytes,
        signature=result.signature,
        sha256=digest.hexdigest(),
    )


async def apply_security_report(
    asset_id: UUID,
    report: SecurityReport,
    *,
    policy: SecurityPolicyConfig,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> None:
    asset = await get_or_raise_not_found(asset_repository.read, asset_id, Asset)

    if asset.status in {AssetStatus.DELETING, AssetStatus.DELETED}:
        return

    if asset.status in {AssetStatus.READY, AssetStatus.REJECTED}:
        if asset.security_report != report:
            raise SecurityReportConflictError()

        return

    if asset.status is not AssetStatus.QUARANTINED:
        raise InvalidStateError("Asset is not awaiting a security verdict.")

    if report.blob != asset.blob:
        raise SecurityReportInvalidError("Security report belongs to another blob.")

    if report.scanner not in policy.allowed_scanners:
        raise SecurityReportInvalidError("Untrusted malware scanner.")

    if report.policy_version != policy.version:
        raise SecurityPolicyChangedError()

    now = datetime.now(UTC)

    # noinspection PyUnreachableCode
    match report.verdict:
        case SecurityVerdict.CLEAN:
            ensure_publishable(asset, report, policy=policy, now=now)
            asset.mark_ready(report=report, now=now)

        case SecurityVerdict.INFECTED | SecurityVerdict.UNSCANNABLE:
            asset.reject(report=report, now=now)

        case _:
            raise SecurityReportInvalidError("Unsupported security verdict.")

    await asset_repository.update(asset)
    await save_events_to_outbox(outbox, asset)
    await uow.commit()
