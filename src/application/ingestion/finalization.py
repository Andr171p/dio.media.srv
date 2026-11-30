"""
Реализация намеренно требует полноценного S3 versioning.
Если VersionId отсутствует, ingestion завершается ошибкой
вместо публикации потенциально изменяемого объекта.
"""

from ddf.application.exceptions import NotFoundError
from ddf.application.storage import MultipartPart, MultipartStorage, ObjectMeta, ObjectStorage
from ddf.domain.exceptions import InvalidStateError

from src.domain.assets import BlobRef
from src.domain.uploads import UploadMode, UploadSession, UploadStatus
from src.domain.uploads.exceptions import InvalidUploadStateError

from .dtos import FinalizedUpload
from .exceptions import (
    MultipartUploadNotFoundError,
    StoragePreconditionFailedError,
    UploadFinalizationUncertainError,
    UploadSizeMismatchError,
)
from .validation import validate_upload_parts


async def finalize_upload(
    upload: UploadSession,
    *,
    storage: ObjectStorage,
    multipart_storage: MultipartStorage,
) -> FinalizedUpload:
    """
    Подтверждает, что клиент действительно передал файл,
    для multipart ещё и завершает физическую загрузку.
    """

    if upload.status is not UploadStatus.FINALIZING:
        raise InvalidUploadStateError()

    if upload.target is None:
        raise InvalidStateError("Upload has no storage target.")

    if upload.mode is UploadMode.MULTIPART:
        meta = await finalize_multipart_upload(upload, storage=storage, multipart_storage=multipart_storage)
    else:
        meta = await storage.get_metadata(upload.target.blob.key)

    if meta.size != upload.spec.size_bytes:
        raise UploadSizeMismatchError(expected=upload.spec.size_bytes, actual=meta.size)

    if not meta.version_id or meta.version_id == "null":
        raise InvalidStateError("Storage did not return an immutable object version.")

    return FinalizedUpload(
        upload_id=upload.id,
        size_bytes=meta.size,
        blob=BlobRef(
            storage_id=upload.target.blob.storage_id,
            key=upload.target.blob.key,
            version_id=meta.version_id,
        ),
    )


async def finalize_multipart_upload(
    upload: UploadSession,
    *,
    storage: ObjectStorage,
    multipart_storage: MultipartStorage,
) -> ObjectMeta:
    target = upload.target

    if target is None or target.provider_upload_id is None:
        raise InvalidStateError("Multipart upload has no provider upload ID.")

    if upload.completion_parts is None:
        raise InvalidStateError("Multipart upload has no completion intent.")

    key = target.blob.key

    # Recovery path: предыдущая попытка могла уже завершить multipart upload.
    if (meta := await find_completed_object(upload, storage=storage)) is not None:
        return meta

    try:
        uploaded_parts = await multipart_storage.list_multipart_parts(
            storage_key=key,
            upload_id=target.provider_upload_id,
        )

        validate_upload_parts(upload, uploaded_parts)

        completed = await multipart_storage.complete_multipart_upload(
            storage_key=key,
            upload_id=target.provider_upload_id,
            parts=[MultipartPart(part_number=number, etag=etag) for number, etag in upload.completion_parts],
        )

    except (MultipartUploadNotFoundError, StoragePreconditionFailedError):
        if (meta := await find_completed_object(upload, storage=storage)) is not None:
            return meta

        raise UploadFinalizationUncertainError(
            upload.id,
            "Cannot establish the result of multipart completion.",
        ) from None

    return await storage.get_metadata(key, version_id=completed.version_id)


async def find_completed_object(upload: UploadSession, *, storage: ObjectStorage) -> ObjectMeta | None:
    """Находит и проверяет уже завершённый объект для сессии загрузки.

    Используется для идемпотентного восстановления (recovery) после сбоев или
    неоднозначных ответов хранилища при завершении загрузки. Проверяет
    уникальный ключ объекта (и зафиксированный ``version_id``, если он задан),
    а также соответствие ожидаемым параметрам сессии (размер и MIME-тип).

    Возвращает ``ObjectMeta``, если объект существует и соответствует сессии,
    или ``None``, если объект в хранилище отсутствует. Выбрасывает
    ``UploadFinalizationUncertainError``, если объект найден, но его параметры
    не совпадают с ожиданиями сессии и не позволяют достоверно подтвердить
    принадлежность результата.
    """

    if (target := upload.target) is None:
        return None

    key = target.blob.key
    version_id = target.blob.version_id

    try:
        meta = await storage.get_metadata(key, version_id=version_id)
    except NotFoundError:
        return None

    if meta.size != upload.spec.size_bytes:
        raise UploadFinalizationUncertainError(
            upload.id,
            (
                f"Object {key!r} has size {meta.size}, "
                f"expected {upload.spec.size_bytes} for upload {upload.id!r}."
            ),
        )

    if meta.content_type != upload.spec.content_type:
        raise UploadFinalizationUncertainError(
            upload.id,
            (
                f"Object {key!r} has content_type {meta.content_type!r}, "
                f"expected {upload.spec.content_type!r} for upload {upload.id!r}."
            ),
        )

    return meta
