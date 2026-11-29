from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.uow import UnitOfWork

from src.application.auth import Auth
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import AssetScope

from .access import read_scoped_asset
from .exceptions import AssetUploadInProgressError
from .repositories import AssetRepository


async def delete_asset(
    auth: Auth,
    asset_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> AssetStatus:
    """Инициирует физическое удаление медиа-объекта.

    Возвращает ``AssetStatus``, чтобы HTTP endpoint мог выбрать правильный статус код.
    """

    asset = await read_scoped_asset(auth, asset_id, scope, asset_repository=asset_repository)

    if asset.status is AssetStatus.PENDING:
        raise AssetUploadInProgressError(asset.id)

    if asset.request_deletion(now=datetime.now(UTC)):
        await asset_repository.update(asset)
        await save_events_to_outbox(outbox, asset)
        await uow.commit()

    return asset.status


__all__ = ["delete_asset"]
