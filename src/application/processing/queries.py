from uuid import UUID

from ddf.application.dtos import OffsetPagination, Page
from ddf.application.utils import get_or_raise_not_found

from src.application.assets import AssetRepository
from src.application.assets.access import read_scoped_asset
from src.application.auth import Auth
from src.domain.assets import Asset, AssetScope
from src.domain.processing import ProcessingJob

from .repositories import ProcessingJobRepository


async def get_asset_job(asset: Asset, job_id: UUID, *, job_repository: ProcessingJobRepository) -> ProcessingJob:
    """Возвращает ``ProcessingJob``, принадлежащий указанному ``Asset``."""

    async def read_scoped(jid: UUID) -> ProcessingJob | None:
        job = await job_repository.read(jid)

        if job is None:
            return None

        if job.asset_id != asset.id or job.scope != asset.scope:
            return None

        return job

    return await get_or_raise_not_found(read_scoped, job_id, ProcessingJob)


async def read_processing_job(
    auth: Auth,
    asset_id: UUID,
    job_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    owned_only: bool = True,
) -> ProcessingJob:
    asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )

    return await get_asset_job(asset, job_id, job_repository=job_repository)


async def list_processing_jobs(
    auth: Auth,
    asset_id: UUID,
    scope: AssetScope,
    *,
    pagination: OffsetPagination,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    owned_only: bool = True,
) -> Page[ProcessingJob]:
    asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )
    return await job_repository.list_by_asset(asset.id, scope=asset.scope, pagination=pagination)


__all__ = ["get_asset_job", "list_processing_jobs", "read_processing_job"]
