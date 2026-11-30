from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.uploads.keys import build_staging_key
from src.domain.assets.models import Asset
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import BlobRef, FileMeta
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import UploadStatus
from src.domain.uploads.vo import UploadTarget
from src.infra.database.repositories import SqlAlchemyAssetRepository, SqlAlchemyUploadSessionRepository
from src.infra.outbox import OUTBOX_CHANNEL
from tests.factories.assets import build_asset, build_asset_scope, build_file_meta
from tests.factories.uploads import build_open_single_session, build_upload_spec, fixed_now


@dataclass(slots=True)
class CommandContext:
    session: AsyncSession
    outbox: SqlAlchemyOutboxStore
    assets: SqlAlchemyAssetRepository
    uploads: SqlAlchemyUploadSessionRepository
    storage: S3Client

    @property
    def uow(self) -> AsyncSession:
        return self.session

    @property
    def multipart_storage(self) -> S3Client:
        return self.storage


@asynccontextmanager
async def command_context(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
) -> AsyncIterator[CommandContext]:
    async with database() as session:
        yield CommandContext(
            session=session,
            outbox=SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL),
            assets=SqlAlchemyAssetRepository(session),
            uploads=SqlAlchemyUploadSessionRepository(session),
            storage=s3_client,
        )


async def persist_asset(database: async_sessionmaker[AsyncSession], asset: Asset) -> Asset:
    async with database() as session:
        await SqlAlchemyAssetRepository(session).create(asset)
        await session.commit()
    return asset


async def persist_upload(database: async_sessionmaker[AsyncSession], upload: UploadSession) -> UploadSession:
    async with database() as session:
        await SqlAlchemyUploadSessionRepository(session).create(upload)
        await session.commit()
    return upload


async def persist_asset_and_upload(
    database: async_sessionmaker[AsyncSession],
    asset: Asset,
    upload: UploadSession,
) -> tuple[Asset, UploadSession]:
    async with database() as session:
        await SqlAlchemyAssetRepository(session).create(asset)
        await SqlAlchemyUploadSessionRepository(session).create(upload)
        await session.commit()
    return asset, upload


async def seed_finalizing_single_upload(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    *,
    content: bytes = b"ingestion-payload",
    content_type: str = "application/octet-stream",
    filename: str = "payload.bin",
    organization_id: UUID | None = None,
    namespace: str = "default",
    created_by: UUID | None = None,
    now: datetime | None = None,
    expires_at: datetime | None = None,
) -> tuple[Asset, UploadSession]:
    """Creates PENDING asset + FINALIZING upload with object already in S3."""
    now = now or fixed_now()
    scope = build_asset_scope(organization_id=organization_id or uuid4(), namespace=namespace)
    asset = build_asset(
        scope=scope,
        status=AssetStatus.PENDING,
        created_by=created_by or uuid4(),
    )
    upload = build_open_single_session(
        now=now,
        asset_id=asset.id,
        scope=scope,
        spec=build_upload_spec(
            filename=filename,
            size_bytes=len(content),
            content_type=content_type,
        ),
        expires_at=expires_at or (now + timedelta(hours=1)),
    )
    key = build_staging_key(scope, upload.id)
    upload.target = UploadTarget(blob=BlobRef(storage_id="primary", key=key), provider_upload_id=None)
    upload.request_completion(parts=(), now=now)
    assert upload.status is UploadStatus.FINALIZING

    await s3_client.upload(content, key, content_type)
    await persist_asset_and_upload(database, asset, upload)
    return asset, upload


def accepted_file_meta(upload: UploadSession, *, content_type: str | None = None) -> FileMeta:
    return build_file_meta(
        filename=upload.spec.filename,
        content_type=content_type or upload.spec.content_type or "application/octet-stream",
        size_bytes=upload.spec.size_bytes,
    )


async def list_version_ids(storage: S3Client, storage_key: str) -> list[str]:
    versions: list[str] = []
    async for item in storage.list_object_versions(prefix=storage_key):
        if item.key == storage_key and item.version_id is not None:
            versions.append(item.version_id)
    return versions
