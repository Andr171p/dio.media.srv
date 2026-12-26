from datetime import UTC, datetime, timedelta

import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.deletion.commands import complete_deletion, delete_asset_objects
from src.application.deletion.config import DeletionConfig
from src.application.deletion.queries import prepare_deletion
from src.application.ingestion.commands import accept_upload
from src.application.ingestion.finalization import finalize_upload
from src.domain.assets.types import AssetStatus
from src.domain.uploads.types import UploadStatus
from tests.integration.helpers import fetch_outbox_types
from tests.integration.support import (
    accepted_file_meta,
    command_context,
    list_version_ids,
    seed_finalizing_single_upload,
)

pytestmark = pytest.mark.integration

CONTENT = b"delete-me-please"


async def _accepted_asset(database, s3_client, *, expires_at: datetime | None = None):
    asset, upload = await seed_finalizing_single_upload(
        database,
        s3_client,
        content=CONTENT,
        expires_at=expires_at,
    )
    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        finalized = await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)
        await accept_upload(
            finalized.upload_id,
            finalized.blob,
            accepted_file_meta(upload),
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )
        return asset.id, finalized.blob.key


async def test_delete_single_asset_removes_all_versions(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset_id, storage_key = await _accepted_asset(
        database,
        s3_client,
        expires_at=now - timedelta(hours=1),
    )
    assert await list_version_ids(s3_client, storage_key)

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
        assert asset is not None
        asset.request_deletion(now=now)
        await ctx.assets.update(asset)
        await ctx.session.commit()

    async with command_context(database, s3_client) as ctx:
        plan = await prepare_deletion(
            asset_id,
            config=DeletionConfig(cleanup_grace_period=timedelta(0)),
            asset_repository=ctx.assets,
            upload_repository=ctx.uploads,
        )
        assert plan.already_deleted is False
        assert storage_key in plan.storage_keys
        await delete_asset_objects(plan, storage=ctx.storage, multipart_storage=ctx.multipart_storage)
        await complete_deletion(
            asset_id,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert await list_version_ids(s3_client, storage_key) == []

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
        upload = await ctx.uploads.read_by_asset_id(asset_id)

    assert asset is not None
    assert asset.status is AssetStatus.DELETED
    assert upload is not None
    assert upload.status is UploadStatus.COMPLETED
    assert "media.asset.deleted" in await fetch_outbox_types(database)


async def test_complete_deletion_is_idempotent(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset_id, storage_key = await _accepted_asset(
        database,
        s3_client,
        expires_at=now - timedelta(hours=1),
    )

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
        assert asset is not None
        asset.request_deletion(now=now)
        await ctx.assets.update(asset)
        await ctx.session.commit()

    async with command_context(database, s3_client) as ctx:
        plan = await prepare_deletion(
            asset_id,
            config=DeletionConfig(cleanup_grace_period=timedelta(0)),
            asset_repository=ctx.assets,
            upload_repository=ctx.uploads,
        )
        await delete_asset_objects(plan, storage=ctx.storage, multipart_storage=ctx.multipart_storage)
        await complete_deletion(
            asset_id,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        await complete_deletion(
            asset_id,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    outbox_types = await fetch_outbox_types(database)
    assert outbox_types.count("media.asset.deleted") == 1
    assert await list_version_ids(s3_client, storage_key) == []


async def test_foreign_key_with_shared_prefix_is_preserved(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    now = datetime.now(UTC)
    asset_id, storage_key = await _accepted_asset(
        database,
        s3_client,
        expires_at=now - timedelta(hours=1),
    )
    foreign_key = f"{storage_key}-sibling"
    await s3_client.upload(b"keep-me", foreign_key, "application/octet-stream")

    async with command_context(database, s3_client) as ctx:
        asset = await ctx.assets.read(asset_id)
        assert asset is not None
        asset.request_deletion(now=now)
        await ctx.assets.update(asset)
        await ctx.session.commit()

    async with command_context(database, s3_client) as ctx:
        plan = await prepare_deletion(
            asset_id,
            config=DeletionConfig(cleanup_grace_period=timedelta(0)),
            asset_repository=ctx.assets,
            upload_repository=ctx.uploads,
        )
        await delete_asset_objects(plan, storage=ctx.storage, multipart_storage=ctx.multipart_storage)

    assert await list_version_ids(s3_client, storage_key) == []
    assert await list_version_ids(s3_client, foreign_key)
