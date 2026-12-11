from __future__ import annotations

from uuid import UUID

import pytest
from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.auth import AuthUser
from src.domain.assets.models import Asset
from src.domain.assets.vo import BlobRef
from src.infra.database.repositories import SqlAlchemyAssetRepository
from tests.support.factories.assets import (
    build_asset_scope,
    build_file_meta,
    build_quarantined_asset,
    build_ready_asset,
)

pytestmark = pytest.mark.integration


@pytest.fixture
async def db_session(database: async_sessionmaker[AsyncSession]) -> AsyncSession:
    async with database() as session:
        yield session


async def persist_asset(
    database: async_sessionmaker[AsyncSession],
    asset: Asset,
) -> Asset:
    async with database() as session:
        repo = SqlAlchemyAssetRepository(session)
        await repo.create(asset)
        await session.commit()
    return asset


@pytest.fixture
async def seed_ready_asset(
    database: async_sessionmaker[AsyncSession],
    s3_client: S3Client,
    user_auth: AuthUser,
    organization_id: UUID,
    namespace: str,
) -> Asset:
    scope = build_asset_scope(organization_id=organization_id, namespace=namespace)
    content = b"ready-asset-payload"
    meta = build_file_meta(
        filename="ready.bin",
        content_type="application/octet-stream",
        size_bytes=len(content),
    )
    blob_key = f"ready/{organization_id}/{namespace}/{user_auth.id}.bin"
    blob = BlobRef(storage_id="primary", key=blob_key)
    asset = build_ready_asset(scope=scope, created_by=user_auth.id, meta=meta, blob=blob)

    await s3_client.upload(content, blob_key, meta.content_type)
    await persist_asset(database, asset)
    return asset


@pytest.fixture
async def seed_quarantined_asset(
    database: async_sessionmaker[AsyncSession],
    user_auth: AuthUser,
    organization_id: UUID,
    namespace: str,
) -> Asset:
    scope = build_asset_scope(organization_id=organization_id, namespace=namespace)
    meta = build_file_meta()
    blob = BlobRef(storage_id="primary", key=f"quarantine/{organization_id}/{namespace}/obj.bin")
    asset = build_quarantined_asset(scope=scope, created_by=user_auth.id, meta=meta, blob=blob)
    await persist_asset(database, asset)
    return asset


@pytest.fixture
async def seed_pending_asset(
    database: async_sessionmaker[AsyncSession],
    user_auth: AuthUser,
    organization_id: UUID,
    namespace: str,
) -> Asset:
    from tests.support.factories.assets import build_asset

    scope = build_asset_scope(organization_id=organization_id, namespace=namespace)
    asset = build_asset(scope=scope, created_by=user_auth.id)
    await persist_asset(database, asset)
    return asset
