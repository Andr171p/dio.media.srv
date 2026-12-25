from copy import deepcopy
from datetime import UTC, datetime
from uuid import UUID

from ddf.application.exceptions import UniqueConstraintViolationError
from ddf.application.outbox import OutboxStore, save_events_to_outbox
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found

from src.application.assets import AssetRepository, read_scoped_asset
from src.application.auth import Auth
from src.domain.assets import Asset, AssetOrigin, AssetRef, AssetScope, AssetStatus
from src.domain.processing import JsonObject, ProcessingFailure, ProcessingJob, ProcessingStatus, logic
from src.infra.observability import media_metrics

from .config import ProcessingConfig
from .dtos import CreateProcessingJobDTO, ProcessingResult
from .exceptions import (
    ProcessingArtifactUnavailableError,
    ProcessingCancellationInProgressError,
    ProcessingSourceUnavailableError,
)
from .fingerprints import build_fingerprint
from .operations import resolve_operation
from .queries import get_asset_job
from .repositories import ProcessingJobRepository
from .validation import validate_processing


def _job_duration_ms(job: ProcessingJob) -> float | None:
    if job.started_at is None or job.finished_at is None:
        return None
    return (job.finished_at - job.started_at).total_seconds() * 1000.0


async def _artifacts_are_ready(job: ProcessingJob, *, asset_repository: AssetRepository) -> bool:
    """Succeeded reuse requires every artifact asset to still be READY."""

    if not job.artifacts:
        return False

    ids = tuple(artifact.id for artifact in job.artifacts)
    assets = await asset_repository.get_by_ids(ids)
    by_id = {asset.id: asset for asset in assets}

    return all((asset := by_id.get(ref.id)) is not None and asset.status is AssetStatus.READY for ref in job.artifacts)


async def _reusable_job(
    *,
    asset_id: UUID,
    fingerprint: str,
    job_repository: ProcessingJobRepository,
    asset_repository: AssetRepository,
) -> ProcessingJob | None:
    existing = await job_repository.find_reusable(asset_id=asset_id, fingerprint=fingerprint)
    if existing is None:
        return None

    if existing.status == ProcessingStatus.CANCELLING:
        raise ProcessingCancellationInProgressError(existing.id)

    if existing.status == ProcessingStatus.SUCCEEDED and not await _artifacts_are_ready(
        existing,
        asset_repository=asset_repository,
    ):
        return None

    return existing


async def _reuse_or_raise_cancellation(
    *,
    asset_id: UUID,
    fingerprint: str,
    job_repository: ProcessingJobRepository,
    asset_repository: AssetRepository,
    cause: BaseException,
) -> ProcessingJob:
    existing = await _reusable_job(
        asset_id=asset_id,
        fingerprint=fingerprint,
        job_repository=job_repository,
        asset_repository=asset_repository,
    )
    if existing is None:
        raise cause

    return existing


async def create_processing_job(
    auth: Auth,
    asset_id: UUID,
    dto: CreateProcessingJobDTO,
    scope: AssetScope,
    *,
    config: ProcessingConfig,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
    owned_only: bool = True,
) -> ProcessingJob:
    """Создание операции на обработку."""

    scoped_asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )

    asset = await get_or_raise_not_found(asset_repository.read_for_share, asset_id, Asset)

    if asset.scope != scoped_asset.scope:
        raise ProcessingSourceUnavailableError(asset.id)

    validate_processing(asset, dto.operation, config)

    prepare = resolve_operation(dto.operation, dto.schema_version)
    request = prepare(asset, dto.params)

    spec = request.spec.model_dump(mode="json")
    execution = deepcopy(request.execution)

    fingerprint = build_fingerprint(
        asset_id=asset.id,
        operation=dto.operation,
        spec=spec,
        schema_version=request.schema_version,
        processor_version=request.processor_version,
        result_version=request.result_version,
        execution=execution,
    )

    if (
        existing := await _reusable_job(
            asset_id=asset_id,
            fingerprint=fingerprint,
            job_repository=job_repository,
            asset_repository=asset_repository,
        )
    ) is not None:
        reason = "succeeded" if existing.status is ProcessingStatus.SUCCEEDED else "active"
        media_metrics.job_reused(operation=existing.operation, reason=reason)
        await uow.commit()
        return existing

    now = datetime.now(UTC)
    job = logic.create_processing_job(
        asset_id=asset.id,
        scope=asset.scope,
        operation=request.operation,
        spec=spec,
        execution=execution,
        fingerprint=fingerprint,
        schema_version=request.schema_version,
        processor_version=request.processor_version,
        result_version=request.result_version,
        now=now,
    )

    try:
        await job_repository.create(job)
        await save_events_to_outbox(outbox, job)
        await uow.commit()
    except UniqueConstraintViolationError as exc:
        await uow.rollback()
        reused = await _reuse_or_raise_cancellation(
            asset_id=asset_id,
            fingerprint=fingerprint,
            job_repository=job_repository,
            asset_repository=asset_repository,
            cause=exc,
        )
        reason = "succeeded" if reused.status is ProcessingStatus.SUCCEEDED else "active"
        media_metrics.job_reused(operation=reused.operation, reason=reason)
        return reused

    media_metrics.job_created(operation=job.operation)
    return job


async def cancel_scoped_processing_job(
    auth: Auth,
    asset_id: UUID,
    job_id: UUID,
    scope: AssetScope,
    *,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
    owned_only: bool = True,
) -> ProcessingJob:
    """API level команда для отмены созданной операции."""

    asset = await read_scoped_asset(
        auth,
        asset_id,
        scope,
        asset_repository=asset_repository,
        owned_only=owned_only,
    )
    job = await get_asset_job(asset, job_id, job_repository=job_repository)
    return await cancel_processing_job(job.id, job_repository=job_repository, outbox=outbox, uow=uow)


async def start_processing_job(
    job_id: UUID,
    *,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ProcessingJob:
    """
    При конкурентном изменении Job optimistic locking должен отклонить устаревший update.
    Activity повторит только короткую команду перехода состояния, а не весь inference.
    """

    job = await get_or_raise_not_found(job_repository.read, job_id, ProcessingJob)

    if job.status.is_terminal or job.status == ProcessingStatus.CANCELLING:
        return job

    asset = await asset_repository.read_for_share(job.asset_id)

    # Заново получаем актуальный Job под блокировкой.
    job = await get_or_raise_not_found(job_repository.read_for_update, job_id, ProcessingJob)

    if job.status.is_terminal or job.status == ProcessingStatus.CANCELLING:
        return job

    if asset is None or not asset.is_ready or asset.scope != job.scope:
        raise ProcessingSourceUnavailableError(job.asset_id)

    changed = job.start(now=datetime.now(UTC))

    if changed:
        await job_repository.update(job)
        await save_events_to_outbox(outbox, job)
        media_metrics.job_started(operation=job.operation)

    await uow.commit()

    return job


async def complete_processing_job(
    job_id: UUID,
    result: ProcessingResult | JsonObject,
    artifacts: tuple[AssetRef, ...],
    *,
    asset_repository: AssetRepository,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ProcessingJob:
    """Успешно завершает обработку."""

    payload: JsonObject = deepcopy(result) if isinstance(result, dict) else result.model_dump(mode="json")

    job = await get_or_raise_not_found(job_repository.read, job_id, ProcessingJob)

    if job.status == ProcessingStatus.SUCCEEDED:
        job.complete(result=payload, artifacts=artifacts, now=datetime.now(UTC))
        return job

    if (source := await asset_repository.read_for_share(job.asset_id)) is None or source.status != AssetStatus.READY:
        raise ProcessingSourceUnavailableError(job.asset_id)

    for artifact in artifacts:
        asset = await asset_repository.read_for_share(artifact.id)

        if asset is None or asset.scope != job.scope or asset.status != AssetStatus.READY:
            raise ProcessingArtifactUnavailableError()

        if asset.origin != AssetOrigin.GENERATED or asset.generated_by_job_id != job.id:
            raise ProcessingArtifactUnavailableError()

    changed = job.complete(result=payload, artifacts=artifacts, now=datetime.now(UTC))
    if changed:
        await job_repository.update(job)
        await save_events_to_outbox(outbox, job)
        media_metrics.job_completed(operation=job.operation, status=job.status.value, duration_ms=_job_duration_ms(job))

    await uow.commit()

    return job


async def fail_processing_job(
    job_id: UUID,
    failure_code: str,
    *,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ProcessingJob:
    """Фиксирует окончательную ошибку обработки."""

    job = await get_or_raise_not_found(job_repository.read_for_update, job_id, ProcessingJob)

    if job.status.is_terminal:
        return job

    # Если отмена уже запрошена, она имеет приоритет
    if job.status == ProcessingStatus.CANCELLING:
        return job

    changed = job.fail(failure=ProcessingFailure(code=failure_code), now=datetime.now(UTC))

    if changed:
        await job_repository.update(job)
        await save_events_to_outbox(outbox, job)
        media_metrics.job_completed(operation=job.operation, status=job.status.value, duration_ms=_job_duration_ms(job))

    await uow.commit()

    return job


async def cancel_processing_job(
    job_id: UUID,
    *,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ProcessingJob:
    """Запрашивает отмену обработки."""

    job = await get_or_raise_not_found(job_repository.read_for_update, job_id, ProcessingJob)

    changed = job.request_cancellation(now=datetime.now(UTC))

    if changed:
        await job_repository.update(job)
        await save_events_to_outbox(outbox, job)
        if job.status.is_terminal:
            media_metrics.job_completed(
                operation=job.operation,
                status=job.status.value,
                duration_ms=_job_duration_ms(job),
            )

    await uow.commit()

    return job


async def confirm_processing_cancellation(
    job_id: UUID,
    *,
    job_repository: ProcessingJobRepository,
    outbox: OutboxStore,
    uow: UnitOfWork,
) -> ProcessingJob:
    """Подтверждает прекращение дальнейшей обработки."""

    job = await get_or_raise_not_found(job_repository.read_for_update, job_id, ProcessingJob)

    if job.status.is_terminal:
        return job

    changed = job.confirm_cancellation(now=datetime.now(UTC))

    if changed:
        await job_repository.update(job)
        await save_events_to_outbox(outbox, job)
        media_metrics.job_completed(
            operation=job.operation,
            status=job.status.value,
            duration_ms=_job_duration_ms(job),
        )

    await uow.commit()

    return job


__all__ = [
    "cancel_processing_job",
    "complete_processing_job",
    "confirm_processing_cancellation",
    "create_processing_job",
    "fail_processing_job",
    "start_processing_job",
]
