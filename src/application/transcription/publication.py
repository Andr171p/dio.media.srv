from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from uuid import UUID

from ddf.application.outbox import OutboxStore
from ddf.application.storage import ObjectStorage, read_bytes
from ddf.application.uow import UnitOfWork
from ddf.application.utils import get_or_raise_not_found

from src.application.assets import AssetRepository, LockableAssetRepository
from src.application.assets.commands import create_generated_asset
from src.application.assets.exceptions import GeneratedAssetConflictError, GeneratedAssetUnavailableError
from src.application.processing import LockableProcessingJobRepository, ProcessingJobRepository
from src.application.processing.commands import complete_processing_job
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.assets import Asset, AssetOrigin, AssetRef, BlobRef, FileMeta, generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import Transcript, TranscriptionResult

TRANSCRIPT_CONTENT_TYPE = "application/json"
TRANSCRIPT_FILENAME = "transcript.json"

MAX_TRANSCRIPT_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class MaterializedTranscript:
    blob: BlobRef
    meta: FileMeta


@dataclass(frozen=True, slots=True)
class PublicationTransaction:
    asset_repository: AssetRepository | LockableAssetRepository
    job_repository: ProcessingJobRepository | LockableProcessingJobRepository
    outbox: OutboxStore
    uow: UnitOfWork


type PublicationScope = Callable[[], AbstractAsyncContextManager[PublicationTransaction]]


async def materialize_transcript(job_id: UUID, *, storage: ObjectStorage, storage_id: str) -> MaterializedTranscript:
    asset_id = generated_asset_id(job_id, "transcript")

    source_key = f"processing/{job_id}/result/transcript.json"
    target_key = f"assets/{asset_id}/transcript.json"

    data = await read_bytes(storage, source_key, max_bytes=MAX_TRANSCRIPT_BYTES)

    # Проверяем структуру до публикации Blob.
    Transcript.model_validate_json(data)

    created = await storage.upload_if_absent(data, target_key, TRANSCRIPT_CONTENT_TYPE)
    object_meta = await storage.get_metadata(target_key)

    if not created:
        existing = await read_bytes(
            storage,
            target_key,
            version_id=object_meta.version_id,
            max_bytes=MAX_TRANSCRIPT_BYTES,
        )

        if existing != data:
            raise GeneratedAssetConflictError(asset_id)

    if object_meta.size != len(data):
        raise GeneratedAssetConflictError(asset_id)

    return MaterializedTranscript(
        blob=BlobRef(storage_id=storage_id, key=target_key, version_id=object_meta.version_id),
        meta=FileMeta(filename=TRANSCRIPT_FILENAME, content_type=TRANSCRIPT_CONTENT_TYPE, size_bytes=len(data)),
    )


async def stage_transcript(
    job_id: UUID,
    *,
    storage: ObjectStorage,
    storage_id: str,
    scope: PublicationScope,
) -> UUID:
    """Создаёт generated ``Asset`` и отправляет его в карантин перед публикацией."""

    async with scope() as tx:
        job = await get_or_raise_not_found(tx.job_repository.read, job_id, ProcessingJob)

        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

    # Внешний I/O выполняется без DB-транзакции.
    materialized = await materialize_transcript(job_id, storage=storage, storage_id=storage_id)

    async with scope() as tx:
        asset = await create_generated_asset(
            job_id,
            "transcript",
            blob=materialized.blob,
            meta=materialized.meta,
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )

        return asset.id


def _build_transcription_result(transcript: Transcript) -> TranscriptionResult:
    return TranscriptionResult(
        language=transcript.language,
        duration_ms=transcript.duration_ms,
        segments_count=transcript.segments_count,
        speakers_count=transcript.speakers_count,
        speaker_scope=transcript.speaker_scope,
    )


async def publish_transcript(job_id: UUID, asset_id: UUID, *, storage: ObjectStorage, scope: PublicationScope) -> None:
    expected_id = generated_asset_id(job_id, "transcript")

    if asset_id != expected_id:
        raise GeneratedAssetConflictError(asset_id)

    async with scope() as tx:
        job = await get_or_raise_not_found(tx.job_repository.read, job_id, ProcessingJob)

        artifact = AssetRef(id=asset_id, type="transcript")

        if job.status == ProcessingStatus.SUCCEEDED:
            if artifact not in job.artifacts:
                raise GeneratedAssetConflictError(asset_id)

            return

        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        asset = await get_or_raise_not_found(tx.asset_repository.read, asset_id, Asset)

        if asset.origin != AssetOrigin.GENERATED or asset.generated_by_job_id != job.id or asset.scope != job.scope:
            raise GeneratedAssetConflictError(asset_id)

        if not asset.is_ready or asset.blob is None:
            raise GeneratedAssetUnavailableError(asset_id)

        blob = asset.blob

    data = await read_bytes(storage, blob.key, version_id=blob.version_id, max_bytes=MAX_TRANSCRIPT_BYTES)

    transcript = Transcript.model_validate_json(data)
    result = _build_transcription_result(transcript)

    async with scope() as tx:
        await complete_processing_job(
            job_id,
            result=result,
            artifacts=(artifact,),
            asset_repository=tx.asset_repository,
            job_repository=tx.job_repository,
            outbox=tx.outbox,
            uow=tx.uow,
        )


__all__ = ["PublicationScope", "publish_transcript", "stage_transcript"]
