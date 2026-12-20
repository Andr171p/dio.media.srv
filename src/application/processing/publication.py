"""Универсальный механизм публикации результата ``ProcessingJob``."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from uuid import UUID

from ddf.application.outbox import OutboxStore
from ddf.application.storage import ObjectStorage, read_bytes
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found

from src.application.assets import AssetRepository
from src.application.assets.commands import create_generated_asset
from src.application.assets.exceptions import GeneratedAssetConflictError
from src.application.processing.commands import complete_processing_job
from src.application.processing.dtos import ProcessingResult
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.processing.repositories import ProcessingJobRepository
from src.domain.assets import AssetRef, BlobRef, FileMeta, generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus

MAX_ARTIFACT_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class PublicationTransaction:
    asset_repository: AssetRepository
    job_repository: ProcessingJobRepository
    outbox: OutboxStore
    uow: UnitOfWork


type PublicationScope = Callable[[], AbstractAsyncContextManager[PublicationTransaction]]


async def stage_job_artifact(
    job_id: UUID,
    *,
    artifact_type: str,
    filename: str,
    content_type: str,
    storage: ObjectStorage,
    storage_id: str,
    scope: PublicationScope,
    max_bytes: int = MAX_ARTIFACT_BYTES,
) -> UUID:
    """Копирует processing/{job_id}/result/{filename} -> assets/{asset_id}/{filename}
    и создаёт QUARANTINED ``Asset``.
    """

    async with scope() as tx:
        job = await get_or_raise_not_found(tx.job_repository.read, job_id, ProcessingJob)
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

    asset_id = generated_asset_id(job_id, artifact_type)
    source_key = f"processing/{job_id}/result/{filename}"
    target_key = f"assets/{asset_id}/{filename}"

    content = await read_bytes(storage, source_key, max_bytes=max_bytes)
    created = await storage.upload_if_absent(content, target_key, content_type)
    meta = await storage.get_metadata(target_key)

    if meta.size != len(content):
        raise GeneratedAssetConflictError(asset_id)

    if not created:
        existing = await read_bytes(storage, target_key, version_id=meta.version_id, max_bytes=max_bytes)
        if existing != content:
            raise GeneratedAssetConflictError(asset_id)

    async with scope() as tx:
        asset = await create_generated_asset(
            job_id,
            artifact_type,
            blob=BlobRef(storage_id=storage_id, key=target_key, version_id=meta.version_id),
            meta=FileMeta(filename=filename, content_type=content_type, size_bytes=len(content)),
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )
        return asset.id


async def publish_job_result(
    job_id: UUID,
    *,
    result: ProcessingResult,
    artifacts: Sequence[AssetRef],
    scope: PublicationScope,
) -> None:
    """Публикует ``ProcessingJob`` со всеми готовыми (READY) артефактами."""

    for ref in artifacts:
        if ref.id != generated_asset_id(job_id, ref.type):
            raise GeneratedAssetConflictError(ref.id)

    async with scope() as tx:
        await complete_processing_job(
            job_id,
            result=result,
            artifacts=tuple(artifacts),
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )


__all__ = ["PublicationScope", "PublicationTransaction", "publish_job_result", "stage_job_artifact"]
