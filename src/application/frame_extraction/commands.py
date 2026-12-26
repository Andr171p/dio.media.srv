"""Application use case ``frame_extraction``: download, extract, checkpoint, result."""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from uuid import UUID

import anyio
from ddf.application.storage import ObjectStorage, local_object, upload_file

from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.video.exceptions import VideoLimitExceededError
from src.application.video.extraction import LocalExtractedFrame, LocalExtractedFrames, extract_and_write_frames
from src.application.video.frame_extractor import VideoFrameExtractor
from src.application.video.probe import VideoProber
from src.domain.assets import AssetRef, generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus

from .config import FrameExtractionConfig
from .consts import FRAME_EXTRACTION_OPERATION
from .dtos import (
    ExtractedFrame,
    ExtractedFrameRecord,
    ExtractFramesExecution,
    ExtractFramesManifest,
    ExtractFramesResult,
    ExtractFramesSpec,
)
from .exceptions import ExtractionConflictError, ExtractionUnavailableError
from .keys import extraction_manifest_key, frame_artifact_type, frame_content_type, frame_filename, frame_result_key
from .manifest import read_manifest, result_from_manifest, validate_execution, validate_manifest

type FrameExtractionTask = Callable[[Callable[[], bool]], LocalExtractedFrames]

type FrameExtractionRunner = Callable[[FrameExtractionTask], Awaitable[LocalExtractedFrames]]

_FRAME_UPLOAD_CONCURRENCY = 8


def _validate_job(job: ProcessingJob) -> tuple[ExtractFramesSpec, ExtractFramesExecution]:
    if job.operation != FRAME_EXTRACTION_OPERATION:
        raise ExtractionConflictError("Unexpected processing operation")

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = ExtractFramesSpec.model_validate(job.spec)
    execution = ExtractFramesExecution.model_validate(job.execution)
    validate_execution(execution)
    return spec, execution


def _build_manifest(
    *,
    job: ProcessingJob,
    spec: ExtractFramesSpec,
    source_key: str,
    source_version_id: str | None,
    execution: ExtractFramesExecution,
    local: LocalExtractedFrames,
) -> ExtractFramesManifest:
    records = tuple(
        ExtractedFrameRecord(
            frame=ExtractedFrame(
                requested_ms=frame.requested_ms,
                actual_ms=frame.actual_ms,
                artifact=AssetRef(
                    id=generated_asset_id(job.id, frame_artifact_type(frame.requested_ms)),
                    type=frame_artifact_type(frame.requested_ms),
                ),
                width=frame.width,
                height=frame.height,
            ),
            object_key=frame_result_key(job.id, frame_filename(frame.requested_ms, spec.format)),
            sha256=frame.sha256,
            size_bytes=frame.size_bytes,
        )
        for frame in local.frames
    )
    return ExtractFramesManifest(
        job_id=job.id,
        fingerprint=job.fingerprint,
        source_key=source_key,
        source_version_id=source_version_id,
        duration_ms=local.duration_ms,
        video_stream_index=local.video_stream_index,
        extraction_version=execution.extraction_version,
        frames=records,
    )


async def _upload_frames_parallel(
    storage: ObjectStorage,
    local: LocalExtractedFrames,
    *,
    job_id: UUID,
    spec: ExtractFramesSpec,
) -> None:
    semaphore = asyncio.Semaphore(_FRAME_UPLOAD_CONCURRENCY)
    content_type = frame_content_type(spec.format)

    async def _upload_one(frame: LocalExtractedFrame) -> None:
        async with semaphore:
            filename = frame_filename(frame.requested_ms, spec.format)
            await upload_file(storage, frame.path, frame_result_key(job_id, filename), content_type)

    async with asyncio.TaskGroup() as group:
        for frame in local.frames:
            group.create_task(_upload_one(frame))


async def _upload_manifest_if_absent(
    storage: ObjectStorage,
    key: str,
    manifest: ExtractFramesManifest,
    *,
    spec: ExtractFramesSpec,
    local: LocalExtractedFrames,
    max_manifest_bytes: int,
) -> bool:
    content = manifest.model_dump_json().encode("utf-8")
    if len(content) > max_manifest_bytes:
        raise VideoLimitExceededError("Extraction manifest exceeds configured limit")

    await _upload_frames_parallel(storage, local, job_id=manifest.job_id, spec=spec)
    return await storage.upload_if_absent(content, key, "application/json")


async def extract_frames(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    storage: ObjectStorage,
    prober: VideoProber,
    extractor: VideoFrameExtractor,
    run_frames: FrameExtractionRunner,
    config: FrameExtractionConfig,
) -> ExtractFramesResult:
    """Скачать видео, извлечь кадры по timestamps и опубликовать checkpoint результата."""

    spec, execution = _validate_job(job)
    key = extraction_manifest_key(job.id)
    validate = partial(
        validate_manifest,
        job=job,
        spec=spec,
        execution=execution,
        source_key=source_key,
        source_version_id=source_version_id,
    )

    if (existing := await read_manifest(storage, key, max_bytes=config.max_manifest_bytes)) is not None:
        validate(existing)
        return result_from_manifest(existing)

    async with (
        local_object(storage, source_key, version_id=source_version_id, max_bytes=config.max_source_bytes) as source,
        anyio.TemporaryDirectory(prefix="frame-extraction-") as directory,
    ):
        workspace = Path(directory)
        info = await prober.probe(source)

        def _work(cancelled: Callable[[], bool]) -> LocalExtractedFrames:
            return extract_and_write_frames(
                source,
                workspace,
                info=info,
                stream_index=spec.video_stream_index,
                timestamps_ms=spec.timestamps_ms,
                max_side=spec.max_side,
                image_format=spec.format,
                extractor=extractor,
                max_total_bytes=config.max_frames_bytes,
                jpeg_quality=execution.jpeg_quality,
                jpeg_subsample=execution.jpeg_subsample,
                cancelled=cancelled,
            )

        local = await run_frames(_work)
        manifest = _build_manifest(
            job=job,
            spec=spec,
            source_key=source_key,
            source_version_id=source_version_id,
            execution=execution,
            local=local,
        )
        validate(manifest)

        if await _upload_manifest_if_absent(
            storage,
            key,
            manifest,
            spec=spec,
            local=local,
            max_manifest_bytes=config.max_manifest_bytes,
        ):
            return result_from_manifest(manifest)

    if (winner := await read_manifest(storage, key, max_bytes=config.max_manifest_bytes)) is None:
        raise ExtractionUnavailableError("Published extraction manifest disappeared")

    validate(winner)
    return result_from_manifest(winner)


__all__ = ["FrameExtractionRunner", "FrameExtractionTask", "extract_frames"]
