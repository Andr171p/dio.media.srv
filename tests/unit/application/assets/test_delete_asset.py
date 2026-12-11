"""delete_asset blocks while unfinished processing jobs exist."""

from __future__ import annotations

import pytest

from src.application.assets.commands import delete_asset
from src.application.assets.exceptions import AssetHasActiveProcessingError, AssetUploadInProgressError
from src.domain.assets.types import AssetStatus
from src.domain.processing import ProcessingStatus
from tests.support.factories.assets import build_asset, build_asset_scope, build_ready_asset
from tests.support.factories.auth import build_auth_user
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork


def _auth_for(asset):
    return build_auth_user(
        user_id=asset.created_by,
        organization_id=asset.scope.organization_id,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_delete_ready_asset_without_jobs() -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    status = await delete_asset(
        _auth_for(asset),
        asset.id,
        scope,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert status is AssetStatus.DELETING
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_delete_blocked_by_running_job() -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    job = make_processing_job(asset=asset, status=ProcessingStatus.RUNNING)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([job])

    with pytest.raises(AssetHasActiveProcessingError) as exc:
        await delete_asset(
            _auth_for(asset),
            asset.id,
            scope,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=FakeOutboxStore(),
            uow=FakeUnitOfWork(),
        )

    assert exc.value.asset_id == asset.id
    assert job.id in exc.value.job_ids


@pytest.mark.unit
@pytest.mark.asyncio
async def test_delete_pending_upload_still_conflicts() -> None:
    scope = build_asset_scope()
    asset = build_asset(scope=scope, status=AssetStatus.PENDING)
    asset_repo = FakeAssetRepository([asset])

    uow = FakeUnitOfWork()
    with pytest.raises(AssetUploadInProgressError):
        await delete_asset(
            _auth_for(asset),
            asset.id,
            scope,
            asset_repository=asset_repo,
            job_repository=FakeProcessingJobRepository(),
            outbox=FakeOutboxStore(),
            uow=uow,
        )

    assert uow.commits == 0
