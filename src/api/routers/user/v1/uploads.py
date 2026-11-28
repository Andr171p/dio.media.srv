from typing import Annotated

from fastapi import APIRouter, status

router = APIRouter(prefix="/uploads", tags=["Uploads"])


@router.put(
    "/{upload_id}",
    status_code=status.HTTP_200_OK,
    summary="Идемпотентное создание загрузки",
)
async def f(): ...


@router.get(
    "/{upload_id}",
    status_code=status.HTTP_200_OK,
    summary="Получить состояние загрузки",
)
async def get_upload(): ...


@router.post(
    "/{upload_id}/grant",
    status_code=status.HTTP_200_OK,
    summary="Выдача или обновление разрешения",
)
async def get_upload_grant(): ...


@router.post(
    "/{upload_id}/parts/sign",
    status_code=status.HTTP_200_OK,
    summary="Подписывание multipart parts",
)
async def sign_upload_parts(): ...


@router.get(
    "/{upload_id}/parts",
    status_code=status.HTTP_200_OK,
    summary="Получить уже загруженные части",
)
async def list_uploaded_parts(): ...


@router.post(
    "/{upload_id}/complete",
    status_code=status.HTTP_200_OK,
    summary="Принятие команды завершения",
)
async def complete_upload(): ...


@router.post(
    "/{upload_id}/abort",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Отмена загрузки",
)
async def abort_upload(): ...
