from datetime import UTC, datetime
from uuid import UUID

from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found

from src.application.auth import Auth
from src.application.processing import ProcessingJobRepository
from src.application.processing.exceptions import ProcessingNotRunningError, ProcessingSourceUnavailableError
from src.domain.assets import Asset, AssetOrigin, AssetScope, AssetStatus, BlobRef, FileMeta, generated_asset_id, logic
from src.domain.processing import ProcessingJob, ProcessingStatus
from src.infra.observability import media_metrics

from .access import read_scoped_asset
from .exceptions import (
    AssetHasActiveProcessingError,
    AssetUploadInProgressError,
    GeneratedAssetConflictError,
    GeneratedAssetUnavailableError,
)
from .repositories import AssetRepository


async def delete_asset(
    auth: Auth,
    asset_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> AssetStatus:
    """Инициирует физическое удаление медиа-объекта.

    Возвращает ``AssetStatus``, чтобы HTTP endpoint мог выбрать правильный статус код.
    Незавершённые processing jobs на этом asset блокируют удаление (409).
    """

    asset = await read_scoped_asset(auth, asset_id, scope, asset_repository=asset_repository)

    if asset.status is AssetStatus.PENDING:
        raise AssetUploadInProgressError(asset.id)

    if unfinished := await job_repository.find_unfinished_by_asset(asset.id):
        media_metrics.delete_blocked()
        raise AssetHasActiveProcessingError(asset.id, job_ids=tuple(job.id for job in unfinished))

    if asset.request_deletion(now=datetime.now(UTC)):
        await asset_repository.update(asset)
        await save_events_to_outbox(outbox, asset)
        await uow.commit()

    return asset.status


def _validate_existing_generated_asset(
    existing: Asset,
    *,
    job: ProcessingJob,
    source: Asset,
    blob: BlobRef,
    meta: FileMeta,
) -> None:
    """Проверка совместимости и валидности уже существующего ``Asset``."""

    if (
        existing.origin != AssetOrigin.GENERATED
        or existing.generated_by_job_id != job.id
        or existing.scope != source.scope
        or existing.blob != blob
        or existing.meta != meta
    ):
        raise GeneratedAssetConflictError(existing.id)

    if existing.status not in {AssetStatus.QUARANTINED, AssetStatus.READY}:
        raise GeneratedAssetUnavailableError(existing.id)

    if job.status not in {ProcessingStatus.RUNNING, ProcessingStatus.SUCCEEDED}:
        raise ProcessingNotRunningError(job.id)


def _build_generated_asset(
    *,
    asset_id: UUID,
    job: ProcessingJob,
    source: Asset,
    blob: BlobRef,
    meta: FileMeta,
) -> Asset:
    """Атомарно создаёт сгенерированный ``Asset`` одной операцией."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    if not source.is_ready:
        raise ProcessingSourceUnavailableError(source.id)

    asset = logic.create_asset(
        asset_id=asset_id,
        scope=source.scope,
        origin=AssetOrigin.GENERATED,
        created_by=source.created_by,
        generated_by_job_id=job.id,
    )
    asset.mark_uploaded(meta=meta, blob=blob)
    return asset


async def create_generated_asset(
    job_id: UUID,
    artifact_type: str,
    *,
    blob: BlobRef,
    meta: FileMeta,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> Asset:
    """Регистрирует уже материализованный generated ``Asset``."""

    snapshot = await get_or_raise_not_found(
        job_repository.read,
        job_id,
        ProcessingJob,
    )

    # Единый порядок блокировок: source -> job -> generated.
    source = await get_or_raise_not_found(asset_repository.read_for_update, snapshot.asset_id, Asset)

    job = await get_or_raise_not_found(job_repository.read_for_update, job_id, ProcessingJob)

    asset_id = generated_asset_id(job.id, artifact_type)

    if source.scope != job.scope:
        raise GeneratedAssetConflictError(asset_id)

    existing = await asset_repository.read_for_update(asset_id)

    if existing is not None:
        _validate_existing_generated_asset(existing, job=job, source=source, blob=blob, meta=meta)
        await uow.commit()
        return existing

    asset = _build_generated_asset(asset_id=asset_id, job=job, source=source, blob=blob, meta=meta)

    await asset_repository.create(asset)

    await save_events_to_outbox(outbox, asset)
    await uow.commit()

    return asset


__all__ = ["create_generated_asset", "delete_asset"]
