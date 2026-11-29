from uuid import UUID

from fastapi import APIRouter, Response, status

from src.api.dependencies.assets import AssetRepositoryDep, CurrentAssetScope
from src.api.dependencies.auth import CurrentUser
from src.api.dependencies.db import DBSession, OutboxDep
from src.api.dependencies.storage import s3_client
from src.api.dependencies.uploads import UploadSessionRepositoryDep, upload_config
from src.application.uploads import (
    CompleteUploadDTO,
    CreateUploadDTO,
    SignUploadPartsDTO,
    UploadAccess,
    UploadedPartResponse,
    UploadGrant,
    UploadPartGrant,
    UploadResponse,
    commands,
    queries,
)
from src.domain.uploads.types import UploadStatus

router = APIRouter(prefix="/uploads", tags=["Uploads"])


@router.put(
    "/{upload_id}",
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_200_OK: {"model": UploadAccess}},
    summary="Идемпотентное создание загрузки",
)
async def prepare_upload(
    response: Response,
    upload_id: UUID,
    dto: CreateUploadDTO,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    upload_repository: UploadSessionRepositoryDep,
    db: DBSession,
) -> UploadAccess:
    result, created = await commands.prepare_upload(
        auth,
        dto,
        scope,
        upload_id=upload_id,
        config=upload_config,
        asset_repository=asset_repository,
        upload_repository=upload_repository,
        storage=s3_client,
        multipart_storage=s3_client,
        uow=db,
    )

    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    response.headers["Location"] = f"/api/user/v1/uploads/{upload_id}"
    response.headers["Cache-Control"] = "no-store"

    return result


@router.get(
    "/{upload_id}",
    status_code=status.HTTP_200_OK,
    summary="Получить состояние загрузки",
)
async def get_upload(
    upload_id: UUID,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    asset_repository: AssetRepositoryDep,
    upload_repository: UploadSessionRepositoryDep,
) -> UploadResponse:
    return await queries.get_upload(
        auth,
        upload_id,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
    )


@router.post(
    "/{upload_id}/grant",
    status_code=status.HTTP_200_OK,
    summary="Выдача или обновление разрешения",
)
async def get_upload_grant(
    response: Response,
    upload_id: UUID,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    upload_repository: UploadSessionRepositoryDep,
    asset_repository: AssetRepositoryDep,
) -> UploadGrant:
    grant = await queries.get_upload_grant(
        auth,
        upload_id,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
        storage=s3_client,
        config=upload_config,
    )
    response.headers["Cache-Control"] = "no-store"
    return grant


@router.post(
    "/{upload_id}/parts/sign",
    status_code=status.HTTP_200_OK,
    summary="Подписывание multipart parts",
)
async def sign_upload_parts(
    response: Response,
    auth: CurrentUser,
    upload_id: UUID,
    dto: SignUploadPartsDTO,
    scope: CurrentAssetScope,
    upload_repository: UploadSessionRepositoryDep,
    asset_repository: AssetRepositoryDep,
) -> list[UploadPartGrant]:
    grants = await queries.sign_upload_parts(
        auth,
        upload_id,
        dto,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
        storage=s3_client,
        config=upload_config,
    )
    response.headers["Cache-Control"] = "no-store"
    return grants


@router.get(
    "/{upload_id}/parts",
    status_code=status.HTTP_200_OK,
    summary="Получить уже загруженные части",
)
async def list_uploaded_parts(
    upload_id: UUID,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    upload_repository: UploadSessionRepositoryDep,
    asset_repository: AssetRepositoryDep,
) -> list[UploadedPartResponse]:
    return await queries.list_uploaded_parts(
        auth,
        upload_id,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
        storage=s3_client,
    )


@router.post(
    "/{upload_id}/complete",
    status_code=status.HTTP_200_OK,
    summary="Принятие команды завершения",
)
async def complete_upload(
    response: Response,
    upload_id: UUID,
    dto: CompleteUploadDTO,
    auth: CurrentUser,
    scope: CurrentAssetScope,
    upload_repository: UploadSessionRepositoryDep,
    asset_repository: AssetRepositoryDep,
    outbox: OutboxDep,
    db: DBSession,
) -> UploadResponse:
    upload = await commands.complete_upload(
        auth,
        upload_id,
        dto,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
        outbox=outbox,
        uow=db,
    )

    if upload.status is UploadStatus.COMPLETED:
        response.status_code = status.HTTP_200_OK
    else:
        response.headers["Retry-After"] = "2"

    response.headers["Location"] = f"/api/user/v1/uploads/{upload_id}"

    return upload


@router.post(
    "/{upload_id}/abort",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Отмена загрузки",
)
async def abort_upload(
    auth: CurrentUser,
    upload_id: UUID,
    scope: CurrentAssetScope,
    upload_repository: UploadSessionRepositoryDep,
    asset_repository: AssetRepositoryDep,
    outbox: OutboxDep,
    db: DBSession,
) -> Response:
    await commands.abort_upload(
        auth,
        upload_id,
        scope,
        upload_repository=upload_repository,
        asset_repository=asset_repository,
        outbox=outbox,
        uow=db,
    )
    return Response(
        status_code=status.HTTP_202_ACCEPTED,
        headers={"Location": f"/api/user/v1/uploads/{upload_id}"},
    )
