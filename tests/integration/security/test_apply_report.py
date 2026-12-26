from datetime import UTC, datetime, timedelta

import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ingestion import ScanTarget
from src.application.ingestion.commands import accept_upload
from src.application.ingestion.finalization import finalize_upload
from src.application.security.commands import apply_security_report, scan_blob
from src.application.security.exceptions import SecurityReportInvalidError
from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetFailureReason, AssetStatus
from src.domain.assets.vo import BlobRef
from tests.integration.helpers import fetch_outbox_types
from tests.integration.support import (
    accepted_file_meta,
    command_context,
    seed_finalizing_single_upload,
)
from tests.support.factories.security import build_security_policy, build_security_report
from tests.support.fakes.security import FakeMalwareScanner

pytestmark = [pytest.mark.integration, pytest.mark.security]

CONTENT = b"security-report-payload"


async def _quarantined_asset(database, s3_client, content: bytes = CONTENT):
    asset, upload = await seed_finalizing_single_upload(database, s3_client, content=content)
    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        finalized = await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)
        target = await accept_upload(
            finalized.upload_id,
            finalized.blob,
            accepted_file_meta(upload),
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )
    assert target is not None
    return asset.id, target


async def test_apply_clean_report_marks_ready(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)
    report = build_security_report(
        blob=target.blob,
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=target.size_bytes,
    )
    policy = build_security_policy()

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=policy,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)

    assert asset is not None
    assert asset.status is AssetStatus.READY
    assert asset.ready_at is not None
    assert asset.security_report == report
    assert asset.failure_reason is None
    assert "media.asset.ready" in await fetch_outbox_types(database)


async def test_apply_clean_report_is_idempotent(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)
    report = build_security_report(
        blob=target.blob,
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=target.size_bytes,
    )
    policy = build_security_policy()

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=policy,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=policy,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert (await fetch_outbox_types(database)).count("media.asset.ready") == 1


async def test_apply_infected_report_rejects(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)
    report = build_security_report(
        blob=target.blob,
        verdict=SecurityVerdict.INFECTED,
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=target.size_bytes,
        signature="Eicar-Test-Signature",
        sha256=None,
    )
    policy = build_security_policy()

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=policy,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)

    assert asset is not None
    assert asset.status is AssetStatus.REJECTED
    assert asset.failure_reason is AssetFailureReason.MALWARE_DETECTED
    assert asset.security_report == report
    assert "media.asset.rejected" in await fetch_outbox_types(database)


async def test_apply_unscannable_report_rejects(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)
    report = build_security_report(
        blob=target.blob,
        verdict=SecurityVerdict.UNSCANNABLE,
        scanned_at=now,
        scanned_bytes=target.size_bytes,
        sha256=None,
    )

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=build_security_policy(),
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
    assert asset is not None
    assert asset.status is AssetStatus.REJECTED


async def test_apply_skips_when_asset_is_deleting(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
        assert asset is not None
        asset.request_deletion(now=now)
        await ctx.assets.update(asset)
        await ctx.session.commit()

    report = build_security_report(
        blob=target.blob,
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=target.size_bytes,
    )
    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=build_security_policy(),
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
    assert asset is not None
    assert asset.status is AssetStatus.DELETING
    assert "media.asset.ready" not in await fetch_outbox_types(database)


async def test_apply_rejects_report_for_other_version(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    now = datetime.now(UTC)
    other = build_security_report(
        blob=BlobRef(
            storage_id=target.blob.storage_id,
            key=target.blob.key,
            version_id="not-the-same",
        ),
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=target.size_bytes,
    )

    async with command_context(database, s3_client) as ctx:
        with pytest.raises(SecurityReportInvalidError, match="another blob"):
            await apply_security_report(
                asset_id,
                other,
                policy=build_security_policy(),
                asset_repository=ctx.assets,
                outbox=ctx.outbox,
                uow=ctx.uow,
            )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
    assert asset is not None
    assert asset.status is AssetStatus.QUARANTINED


async def test_scan_blob_then_apply_clean(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset_id, target = await _quarantined_asset(database, s3_client)
    scanner = FakeMalwareScanner(verdict=SecurityVerdict.CLEAN)
    policy = build_security_policy()

    report = await scan_blob(
        ScanTarget(asset_id=asset_id, blob=target.blob, size_bytes=target.size_bytes),
        storage=s3_client,
        scanner=scanner,
        policy_version=policy.version,
    )
    assert report.verdict is SecurityVerdict.CLEAN
    assert report.sha256 is not None
    assert scanner.calls == 1

    async with command_context(database, s3_client) as ctx:
        await apply_security_report(
            asset_id,
            report,
            policy=policy,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
    assert asset is not None
    assert asset.status is AssetStatus.READY
