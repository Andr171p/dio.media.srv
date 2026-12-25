from uuid import UUID

from ddf.application.dtos import Page, PaginationQuery
from fastapi import APIRouter, Response, status

from src.api.dependencies.assets import AssetRepositoryDep, CurrentAssetScope
from src.api.dependencies.auth import CurrentClient
from src.api.dependencies.db import DBSession, OutboxDep
from src.api.dependencies.processing import ProcessingJobRepositoryDep, processing_config
from src.application.processing import commands, queries
from src.application.processing.builders import build_processing_job_response
from src.application.processing.dtos import CreateProcessingJobDTO, ProcessingJobResponse
from src.domain.processing import ProcessingStatus

router = APIRouter(prefix="/assets/{asset_id}/processing-jobs", tags=["Processing"])


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        status.HTTP_200_OK: {
            "model": ProcessingJobResponse,
            "description": "Имеющийся результат завершенной обработки",
        }
    },
    summary="Создать задачу на обработку",
)
async def create_processing_job(
    asset_id: UUID,
    auth: CurrentClient,
    scope: CurrentAssetScope,
    dto: CreateProcessingJobDTO,
    asset_repository: AssetRepositoryDep,
    job_repository: ProcessingJobRepositoryDep,
    outbox: OutboxDep,
    db: DBSession,
    response: Response,
) -> ProcessingJobResponse:
    job = await commands.create_processing_job(
        auth,
        asset_id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repository,
        job_repository=job_repository,
        outbox=outbox,
        uow=db,
        owned_only=False,
    )

    if job.status == ProcessingStatus.SUCCEEDED:
        response.status_code = status.HTTP_200_OK

    response.headers["Location"] = f"/api/service/v1/assets/{asset_id}/processing-jobs/{job.id}"

    return build_processing_job_response(job)


@router.get(
    "/{job_id}",
    status_code=status.HTTP_200_OK,
    summary="Получить задачу на обработку",
)
async def get_processing_job(
    asset_id: UUID,
    job_id: UUID,
    auth: CurrentClient,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    job_repository: ProcessingJobRepositoryDep,
    response: Response,
) -> ProcessingJobResponse:
    job = await queries.read_processing_job(
        auth,
        asset_id,
        job_id,
        scope,
        asset_repository=asset_repository,
        job_repository=job_repository,
        owned_only=False,
    )

    response.headers["Cache-Control"] = "no-store"

    return build_processing_job_response(job)


@router.get(
    "",
    status_code=status.HTTP_200_OK,
    summary="Получить список операции на обработку",
)
async def list_processing_jobs(
    asset_id: UUID,
    auth: CurrentClient,
    pagination: PaginationQuery,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    job_repository: ProcessingJobRepositoryDep,
) -> Page[ProcessingJobResponse]:
    jobs = await queries.list_processing_jobs(
        auth,
        asset_id,
        scope,
        pagination=pagination,
        asset_repository=asset_repository,
        job_repository=job_repository,
        owned_only=False,
    )
    return jobs.map(build_processing_job_response)


@router.post(
    "/{job_id}/cancel",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_202_ACCEPTED: {
            "model": ProcessingJobResponse,
            "description": "Запрашивает отмену текущей операции",
        },
    },
    summary="Отменить операцию на обработку",
)
async def cancel_processing_job(
    asset_id: UUID,
    job_id: UUID,
    auth: CurrentClient,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    job_repository: ProcessingJobRepositoryDep,
    outbox: OutboxDep,
    db: DBSession,
    response: Response,
) -> ProcessingJobResponse:
    job = await commands.cancel_scoped_processing_job(
        auth,
        asset_id,
        job_id,
        scope,
        asset_repository=asset_repository,
        job_repository=job_repository,
        outbox=outbox,
        uow=db,
        owned_only=False,
    )

    if job.status == ProcessingStatus.CANCELLING:
        response.status_code = status.HTTP_202_ACCEPTED

    return build_processing_job_response(job)
