from typing import cast

from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing
from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.storage import MultipartStorage, VersionedStorage
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found
from ddf.domain.exceptions import InvalidStateError

from src.application.assets import AssetRepository
from src.domain.assets import Asset, AssetStatus

from .dtos import DeletionPlan
from .exceptions import DeletionNotDueError, StorageCleanupIncompleteError


async def complete_deletion(
    asset_id: UUID,
    *,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> None:
    """Переводит медиа-объект в финальное состояние ``DELETED`` и фиксирует события.

    Работает идемпотентно для уже удалённых медиа-объектов и требует статуса
    ``DELETING`` на входе. При успешном переходе сохраняет сущность,
    доменные события в outbox и коммитит транзакцию.
    """

    asset = await get_or_raise_not_found(asset_repository.read, asset_id, Asset)

    if asset.status is AssetStatus.DELETED:
        return

    if asset.status is not AssetStatus.DELETING:
        raise InvalidStateError("Asset is not awaiting deletion.")

    if asset.mark_deleted(now=datetime.now(UTC)):
        await asset_repository.update(asset)
        await save_events_to_outbox(outbox, asset)
        await uow.commit()


async def _take_matching[T](source: AsyncIterator[T], predicate: Callable[[T], bool], *, limit: int) -> list[T]:
    items: list[T] = []

    async with aclosing(cast(AsyncGenerator[T], source)):
        async for item in source:
            if not predicate(item):
                continue

            items.append(item)

            if len(items) >= limit:
                break

    return items


async def purge_storage_key(
    storage_key: str,
    *,
    storage: VersionedStorage,
    multipart_storage: MultipartStorage,
    batch_size: int = 100,
    max_rounds: int = 20,
) -> None:
    """Удаляет версии объекта и незавершённые multipart-загрузки для ключа.

    Выполняет до ``max_rounds`` итераций пачками по ``batch_size`` элементов,
    отменяя зависшие multipart uploads и удаляя версии/маркеры удаления с точным
    совпадением ``storage_key``. Выбрасывает ``StorageCleanupIncompleteError``,
    если очистка не завершилась за отведённое число раундов.
    """

    if batch_size <= 0 or max_rounds <= 0:
        raise ValueError("Cleanup limits must be positive.")

    for _ in range(max_rounds):
        uploads = await _take_matching(
            multipart_storage.list_multipart_uploads(prefix=storage_key),
            lambda item: item.key == storage_key,
            limit=batch_size,
        )

        for upload in uploads:
            await multipart_storage.abort_multipart_upload(storage_key=storage_key, upload_id=upload.upload_id)

        versions = await _take_matching(
            storage.list_object_versions(prefix=storage_key),
            lambda item: item.key == storage_key,
            limit=batch_size,
        )

        for version in versions:
            await storage.delete(storage_key=storage_key, version_id=version.version_id)

        if not uploads and not versions:
            return

    raise StorageCleanupIncompleteError("Storage cleanup has not converged.")


async def delete_asset_objects(
    plan: DeletionPlan,
    *,
    storage: VersionedStorage,
    multipart_storage: MultipartStorage,
) -> None:
    """Очищает объекты и multipart-загрузки медиа-объекта согласно плану удаления.

    Ничего не делает, если ``plan.already_deleted`` истинно. Выбрасывает
    ``DeletionNotDueError``, если текущий момент времени ещё не достиг
    ``plan.cleanup_not_before``.
    """

    if plan.already_deleted:
        return

    if datetime.now(UTC) < plan.cleanup_not_before:
        raise DeletionNotDueError("Deletion not due error.")

    for storage_key in plan.storage_keys:
        await purge_storage_key(storage_key, storage=storage, multipart_storage=multipart_storage)


__all__ = ["complete_deletion", "delete_asset_objects"]
