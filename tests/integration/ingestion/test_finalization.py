import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ingestion.exceptions import UploadSizeMismatchError
from src.application.ingestion.finalization import finalize_upload
from src.domain.uploads.types import UploadStatus
from tests.integration.support import command_context, seed_finalizing_single_upload

pytestmark = pytest.mark.integration

CONTENT = b"finalize-me-please"


async def test_finalize_single_upload_returns_immutable_blob_ref(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    _asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)

    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        result = await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)

    assert result.upload_id == upload.id
    assert result.size_bytes == len(CONTENT)
    assert result.blob.key == upload.target.blob.key
    assert result.blob.version_id
    assert result.blob.version_id != "null"

    meta = await s3_client.get_metadata(result.blob.key, version_id=result.blob.version_id)
    assert meta.size == len(CONTENT)
    assert meta.version_id == result.blob.version_id


async def test_finalize_rejects_size_mismatch(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    _asset, upload = await seed_finalizing_single_upload(
        database,
        s3_client,
        content=CONTENT,
    )
    # Overwrite object with different size after intent was recorded.
    await s3_client.upload(b"xx", upload.target.blob.key, "application/octet-stream")

    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        with pytest.raises(UploadSizeMismatchError):
            await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)


async def test_finalize_rejects_when_object_missing(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    from ddf.application.exceptions import NotFoundError

    _asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)
    versions = []
    async for item in s3_client.list_object_versions(prefix=upload.target.blob.key):
        if item.key == upload.target.blob.key:
            versions.append(item.version_id)
    for version_id in versions:
        await s3_client.delete(storage_key=upload.target.blob.key, version_id=version_id)

    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        with pytest.raises(NotFoundError):
            await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)


async def test_finalize_requires_finalizing_status(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> None:
    from src.domain.uploads.exceptions import InvalidUploadStateError

    _asset, upload = await seed_finalizing_single_upload(database, s3_client, content=CONTENT)

    async with command_context(database, s3_client) as ctx:
        loaded = await ctx.uploads.read(upload.id)
        assert loaded is not None
        loaded.status = UploadStatus.OPEN
        with pytest.raises(InvalidUploadStateError):
            await finalize_upload(loaded, storage=ctx.storage, multipart_storage=ctx.multipart_storage)
