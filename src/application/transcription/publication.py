"""Публикация результата транскрибации поверх общего ``processing.publication``."""

from uuid import UUID

from ddf.application.storage import ObjectStorage, read_bytes

from src.application.processing.publication import (
    PublicationScope,
    PublicationTransaction,
    publish_job_result,
    read_staged_artifact_bytes,
    stage_job_artifact,
)
from src.domain.assets import AssetRef

from .dtos import Transcript, TranscriptionResult

TRANSCRIPT_CONTENT_TYPE = "application/json"
TRANSCRIPT_FILENAME = "transcript.json"
TRANSCRIPT_ARTIFACT_TYPE = "transcript"

MAX_TRANSCRIPT_BYTES = 64 * 1024 * 1024


def build_transcription_result(transcript: Transcript) -> TranscriptionResult:
    return TranscriptionResult(
        language=transcript.language,
        duration_ms=transcript.duration_ms,
        segments_count=transcript.segments_count,
        speakers_count=transcript.speakers_count,
        speaker_scope=transcript.speaker_scope,
    )


async def read_transcription_summary(job_id: UUID, *, storage: ObjectStorage) -> TranscriptionResult:
    source_key = f"processing/{job_id}/result/{TRANSCRIPT_FILENAME}"
    data = await read_bytes(storage, source_key, max_bytes=MAX_TRANSCRIPT_BYTES)
    transcript = Transcript.model_validate_json(data)
    return build_transcription_result(transcript)


async def stage_transcript(
    job_id: UUID,
    *,
    storage: ObjectStorage,
    storage_id: str,
    scope: PublicationScope,
) -> UUID:
    source_key = f"processing/{job_id}/result/{TRANSCRIPT_FILENAME}"
    Transcript.model_validate_json(await read_bytes(storage, source_key, max_bytes=MAX_TRANSCRIPT_BYTES))
    return await stage_job_artifact(
        job_id,
        artifact_type=TRANSCRIPT_ARTIFACT_TYPE,
        filename=TRANSCRIPT_FILENAME,
        content_type=TRANSCRIPT_CONTENT_TYPE,
        storage=storage,
        storage_id=storage_id,
        scope=scope,
        max_bytes=MAX_TRANSCRIPT_BYTES,
    )


async def publish_transcript(job_id: UUID, asset_id: UUID, *, storage: ObjectStorage, scope: PublicationScope) -> None:
    data = await read_staged_artifact_bytes(
        job_id,
        asset_id,
        artifact_type=TRANSCRIPT_ARTIFACT_TYPE,
        storage=storage,
        scope=scope,
        max_bytes=MAX_TRANSCRIPT_BYTES,
    )
    if data is None:
        return

    transcript = Transcript.model_validate_json(data)
    await publish_job_result(
        job_id,
        result=build_transcription_result(transcript),
        artifacts=(AssetRef(id=asset_id, type=TRANSCRIPT_ARTIFACT_TYPE),),
        scope=scope,
    )


__all__ = [
    "TRANSCRIPT_ARTIFACT_TYPE",
    "TRANSCRIPT_CONTENT_TYPE",
    "TRANSCRIPT_FILENAME",
    "PublicationScope",
    "PublicationTransaction",
    "build_transcription_result",
    "publish_transcript",
    "read_transcription_summary",
    "stage_transcript",
]
