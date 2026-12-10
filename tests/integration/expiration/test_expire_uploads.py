from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.commands import expire_uploads_batch
from src.domain.assets.types import AssetStatus
from src.domain.uploads.types import UploadStatus
from tests.support.factories.assets import build_asset, build_asset_scope
from tests.support.factories.uploads import (
    build_open_single_session,
    build_single_upload_session,
    build_upload_spec,
    fixed_now,
)
from tests.integration.helpers import fetch_outbox_types
from tests.integration.support import command_context, persist_asset_and_upload

pytestmark = pytest.mark.integration


async def _seed_expired_open(
    database,
    *,
    now: datetime,
    status: UploadStatus = UploadStatus.OPEN,
):
    scope = build_asset_scope(organization_id=uuid4())
    asset = build_asset(scope=scope, status=AssetStatus.PENDING, created_by=uuid4())
    if status is UploadStatus.OPEN:
        upload = build_open_single_session(
            now=now - timedelta(hours=2),
            asset_id=asset.id,
            scope=scope,
            spec=build_upload_spec(size_bytes=32),
            expires_at=now - timedelta(minutes=5),
        )
    else:
        upload = build_single_upload_session(
            now=now - timedelta(hours=2),
            asset_id=asset.id,
            scope=scope,
            status=status,
            spec=build_upload_spec(size_bytes=32),
            expires_at=now - timedelta(minutes=5),
        )
    await persist_asset_and_upload(database, asset, upload)
    return asset, upload


async def test_expire_batch_marks_open_uploads(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset, upload = await _seed_expired_open(database, now=now)

    async with command_context(database, s3_client) as ctx:
        processed = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert processed == 1

    async with command_context(database, s3_client) as ctx:
        stored_upload = await ctx.uploads.read(upload.id)
        stored_asset = await ctx.assets.read(asset.id)

    assert stored_upload is not None
    assert stored_asset is not None
    assert stored_upload.status is UploadStatus.EXPIRED
    assert stored_asset.status is AssetStatus.DELETING

    outbox_types = await fetch_outbox_types(database)
    assert "upload.expired" in outbox_types
    assert "asset.deletion_requested" in outbox_types


async def test_expire_batch_processes_initializing(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset, upload = await _seed_expired_open(database, now=now, status=UploadStatus.INITIALIZING)

    async with command_context(database, s3_client) as ctx:
        processed = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert processed == 1
    async with command_context(database, s3_client) as ctx:
        stored_upload = await ctx.uploads.read(upload.id)
        stored_asset = await ctx.assets.read(asset.id)
    assert stored_upload is not None and stored_upload.status is UploadStatus.EXPIRED
    assert stored_asset is not None and stored_asset.status is AssetStatus.DELETING


async def test_expire_batch_ignores_finalizing_with_elapsed_ttl(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset, upload = await _seed_expired_open(database, now=now, status=UploadStatus.FINALIZING)

    async with command_context(database, s3_client) as ctx:
        processed = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert processed == 0
    async with command_context(database, s3_client) as ctx:
        stored_upload = await ctx.uploads.read(upload.id)
        stored_asset = await ctx.assets.read(asset.id)
    assert stored_upload is not None and stored_upload.status is UploadStatus.FINALIZING
    assert stored_asset is not None and stored_asset.status is AssetStatus.PENDING


async def test_expire_batch_ignores_unexpired_sessions(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = fixed_now()
    scope = build_asset_scope(organization_id=uuid4())
    asset = build_asset(scope=scope, status=AssetStatus.PENDING, created_by=uuid4())
    upload = build_open_single_session(
        now=now,
        asset_id=asset.id,
        scope=scope,
        expires_at=datetime.now(UTC) + timedelta(hours=2),
    )
    await persist_asset_and_upload(database, asset, upload)

    async with command_context(database, s3_client) as ctx:
        processed = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert processed == 0


async def test_expire_batch_respects_limit(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    first_asset, first_upload = await _seed_expired_open(database, now=now)
    second_asset, second_upload = await _seed_expired_open(database, now=now)

    async with command_context(database, s3_client) as ctx:
        processed = await expire_uploads_batch(
            limit=1,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert processed == 1

    async with command_context(database, s3_client) as ctx:
        statuses = {
            first_upload.id: (await ctx.uploads.read(first_upload.id)).status,
            second_upload.id: (await ctx.uploads.read(second_upload.id)).status,
        }
        asset_statuses = {
            first_asset.id: (await ctx.assets.read(first_asset.id)).status,
            second_asset.id: (await ctx.assets.read(second_asset.id)).status,
        }

    expired = [upload_id for upload_id, status in statuses.items() if status is UploadStatus.EXPIRED]
    pending = [upload_id for upload_id, status in statuses.items() if status is UploadStatus.OPEN]
    assert len(expired) == 1
    assert len(pending) == 1
    assert sum(1 for status in asset_statuses.values() if status is AssetStatus.DELETING) == 1
    assert sum(1 for status in asset_statuses.values() if status is AssetStatus.PENDING) == 1


async def test_expire_batch_idempotent_after_commit(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    await _seed_expired_open(database, now=now)

    async with command_context(database, s3_client) as ctx:
        first = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )
    async with command_context(database, s3_client) as ctx:
        second = await expire_uploads_batch(
            limit=10,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert first == 1
    assert second == 0
    outbox_types = await fetch_outbox_types(database)
    assert outbox_types.count("upload.expired") == 1
    assert outbox_types.count("asset.deletion_requested") == 1
