from datetime import UTC, datetime

import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ingestion.commands import accept_upload
from src.application.ingestion.exceptions import UploadAcceptanceConflictError
from src.application.ingestion.finalization import finalize_upload
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import BlobRef, FileMeta
from src.domain.uploads.types import UploadStatus
from tests.integration.support import (
    accepted_file_meta,
    command_context,
    seed_finalizing_single_upload,
)

pytestmark = pytest.mark.integration

CONTENT = b"accept-me-please"


async def _finalize(database, s3_client, upload_id):
    async with command_context(database, s3_client) as ctx:
        upload = await ctx.uploads.read(upload_id)
        assert upload is not None
        return await finalize_upload(upload, storage=ctx.storage, multipart_storage=ctx.multipart_storage)


async def test_accept_upload_completes_and_quarantines(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    finalized = await _finalize(database, s3_client, upload.id)
    meta = accepted_file_meta(upload)

    async with command_context(database, s3_client) as ctx:
        target = await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert target is not None
    assert target.asset_id == asset.id
    assert target.blob == finalized.blob
    assert target.size_bytes == len(CONTENT)

    async with command_context(database, s3_client) as ctx:
        stored_upload = await ctx.uploads.read(upload.id)
        stored_asset = await ctx.assets.read(asset.id)

    assert stored_upload is not None
    assert stored_asset is not None
    assert stored_upload.status is UploadStatus.COMPLETED
    assert stored_asset.status is AssetStatus.QUARANTINED
    assert stored_asset.blob == finalized.blob
    assert stored_asset.meta == meta


async def test_accept_upload_idempotent_same_blob(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    finalized = await _finalize(database, s3_client, upload.id)
    meta = accepted_file_meta(upload)

    async with command_context(database, s3_client) as ctx:
        first = await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        second = await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert first == second
    assert first is not None
    assert first.asset_id == asset.id


async def test_accept_upload_conflict_on_different_blob(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    _asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    finalized = await _finalize(database, s3_client, upload.id)
    meta = accepted_file_meta(upload)

    async with command_context(database, s3_client) as ctx:
        await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    other_blob = BlobRef(storage_id="primary", key=finalized.blob.key, version_id="other-version")
    async with command_context(database, s3_client) as ctx:
        with pytest.raises(UploadAcceptanceConflictError):
            await accept_upload(
                finalized.upload_id,
                other_blob,
                meta,
                upload_repository=ctx.uploads,
                asset_repository=ctx.assets,
                outbox=ctx.outbox,
                uow=ctx.uow,
            )


async def test_accept_upload_conflict_on_different_meta(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    _asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    finalized = await _finalize(database, s3_client, upload.id)
    meta = accepted_file_meta(upload)

    async with command_context(database, s3_client) as ctx:
        await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    other_meta = FileMeta(filename="other.bin", content_type=meta.content_type, size_bytes=meta.size_bytes)
    async with command_context(database, s3_client) as ctx:
        with pytest.raises(UploadAcceptanceConflictError):
            await accept_upload(
                finalized.upload_id,
                finalized.blob,
                other_meta,
                upload_repository=ctx.uploads,
                asset_repository=ctx.assets,
                outbox=ctx.outbox,
                uow=ctx.uow,
            )


async def test_accept_returns_none_when_asset_already_deleted(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    finalized = await _finalize(database, s3_client, upload.id)
    meta = accepted_file_meta(upload)
    now = datetime.now(UTC)

    async with command_context(database, s3_client) as ctx:
        await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    async with command_context(database, s3_client) as ctx:
        stored = await ctx.assets.read(asset.id)
        assert stored is not None
        stored.request_deletion(now=now)
        stored.mark_deleted(now=now)
        await ctx.assets.update(stored)
        await ctx.session.commit()

    async with command_context(database, s3_client) as ctx:
        result = await accept_upload(
            finalized.upload_id,
            finalized.blob,
            meta,
            upload_repository=ctx.uploads,
            asset_repository=ctx.assets,
            outbox=ctx.outbox,
            uow=ctx.uow,
        )

    assert result is None

    async with command_context(database, s3_client) as ctx:
        stored = await ctx.assets.read(asset.id)
    assert stored is not None
    assert stored.status is AssetStatus.DELETED
