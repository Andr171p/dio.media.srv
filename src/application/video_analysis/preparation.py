"""Подготовка и сохранение аудио и кадров."""

from typing import Literal

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from uuid import UUID, uuid4

import anyio
from ddf.application.storage import ObjectStorage, local_object, upload_file

from src.application.audio.synchronization import (
    SYNCHRONIZED_CHANNELS,
    SYNCHRONIZED_SAMPLE_RATE,
    AudioSlice,
    SynchronizedAudioExtractor,
)
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.video.decoder import VideoDecoder
from src.application.video.dtos import SamplingPolicy
from src.application.video.exceptions import UnsupportedVideoError, VideoLimitExceededError
from src.application.video.preparation import CandidatesSelector, LocalPreparedFrames, VideoSlice, prepare_frames
from src.application.video.probe import VideoInfo, VideoProber
from src.application.video.track_selection import select_audio_stream, select_video_stream
from src.application.video.types import FrameSelectionReason
from src.domain.processing import ProcessingJob, ProcessingStatus

from .config import VideoAnalysisConfig
from .dtos import (
    AnalysisGap,
    PreparedFrame,
    PreparedVideoManifest,
    TimeRange,
    VideoAnalysisExecution,
    VideoAnalysisSpec,
)
from .exceptions import PreparationConflictError, PreparationUnavailableError
from .keys import preparation_manifest_key, prepared_audio_key, prepared_frame_key
from .manifest import (
    read_manifest,
    resolve_processed_range,
    validate_execution,
    validate_manifest,
)
from .types import VideoFailurePolicy

type FramePreparationTask = Callable[[Callable[[], bool]], LocalPreparedFrames]

type FramePreparationRunner = Callable[[FramePreparationTask], Awaitable[LocalPreparedFrames]]

type CandidateSelectorFactory = Callable[[SamplingPolicy], CandidatesSelector]

_EMPTY_FRAMES = LocalPreparedFrames(frames=(), candidates_count=0, budget_blocked_candidates=0, total_bytes=0)
_FRAME_UPLOAD_CONCURRENCY = 8


@dataclass(frozen=True, slots=True)
class _PreparedAudio:
    stream_index: int
    path: Path
    object_key: str
    sha256: str
    size_bytes: int


def _file_meta(path: Path, max_bytes: int) -> tuple[str, int]:
    """Синхронно вычисляет размер и SHA-256 (вызывается в worker thread)."""

    size = path.stat().st_size

    if not 0 < size <= max_bytes:
        raise VideoLimitExceededError("Prepared audio exceeds workspace limit")

    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest(), size


def _validate_job(job: ProcessingJob) -> tuple[VideoAnalysisSpec, VideoAnalysisExecution]:
    """Валидация ``ProcessingJob`` и recovery."""

    if job.operation != "video_analysis":
        raise PreparationConflictError("Unexpected processing operation")

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = VideoAnalysisSpec.model_validate(job.spec)
    execution = VideoAnalysisExecution.model_validate(job.execution)
    validate_execution(spec, execution)

    return spec, execution


type GapCapability = Literal["transcription", "ocr", "vision"]


def _make_gap(processed: TimeRange, capability: GapCapability, reason: str) -> AnalysisGap:
    if processed.end_ms is None:
        raise UnsupportedVideoError("Processed range end must be resolved")

    return AnalysisGap(start_ms=processed.start_ms, end_ms=processed.end_ms, capability=capability, reason=reason)


async def _prepare_visual_frames(
    source: Path,
    workspace: Path,
    *,
    info: VideoInfo,
    processed: TimeRange,
    capabilities: tuple[GapCapability, ...],
    spec: VideoAnalysisSpec,
    execution: VideoAnalysisExecution,
    decoder: VideoDecoder,
    selector_factory: CandidateSelectorFactory,
    run_frames: FramePreparationRunner,
    max_frames_bytes: int,
    best_effort: bool,
) -> tuple[int | None, LocalPreparedFrames, tuple[AnalysisGap, ...]]:
    if not capabilities:
        return None, _EMPTY_FRAMES, ()

    if processed.end_ms is None:
        raise UnsupportedVideoError("Processed range end must be resolved")

    video = select_video_stream(info, index=spec.video_stream_index)

    video_slice = VideoSlice(
        stream_index=video.index,
        origin_us=info.origin_us,
        start_ms=processed.start_ms,
        end_ms=processed.end_ms,
    )

    def _work(cancelled: Callable[[], bool]) -> LocalPreparedFrames:
        return prepare_frames(
            source,
            workspace,
            video_slice=video_slice,
            policy=execution.sampling,
            decoder=decoder,
            selector=selector_factory(execution.sampling),
            max_total_bytes=max_frames_bytes,
            coverage_window_ms=execution.coverage_window_ms,
            cancelled=cancelled,
        )

    local = await run_frames(_work)

    if local.frames:
        return video.index, local, ()

    if not best_effort:
        raise UnsupportedVideoError("No capabilities frames in requested range")

    gaps = tuple(_make_gap(processed, capability, "no_visual_frames") for capability in capabilities)
    return video.index, local, gaps


async def _prepare_audio(
    source: Path,
    workspace: Path,
    *,
    job_id: UUID,
    generation_id: UUID,
    info: VideoInfo,
    processed: TimeRange,
    spec: VideoAnalysisSpec,
    extractor: SynchronizedAudioExtractor,
    max_audio_bytes: int,
    best_effort: bool,
) -> tuple[_PreparedAudio | None, tuple[AnalysisGap, ...]]:
    """Подготовка аудио."""

    if spec.transcription is None:
        return None, ()

    if not info.audio_streams and spec.audio_stream_index is None and best_effort:
        return None, (_make_gap(processed, "transcription", "missing_audio_stream"),)

    if processed.end_ms is None:
        raise UnsupportedVideoError("Processed range end must be resolved")

    audio = select_audio_stream(info, index=spec.audio_stream_index)
    audio_slice = AudioSlice(
        stream_index=audio.index,
        origin_us=info.origin_us,
        start_ms=processed.start_ms,
        end_ms=processed.end_ms,
    )
    audio_path = workspace / "audio.wav"
    audio_info = await extractor.extract_synchronized(
        source,
        audio_path,
        audio_slice=audio_slice,
        max_output_bytes=max_audio_bytes,
    )

    if (
        audio_info.duration_ms != audio_slice.duration_ms
        or audio_info.sample_rate != SYNCHRONIZED_SAMPLE_RATE
        or audio_info.channels != SYNCHRONIZED_CHANNELS
    ):
        raise PreparationConflictError("Unexpected synchronized audio layout")

    sha256, size = await anyio.to_thread.run_sync(_file_meta, audio_path, max_audio_bytes)
    prepared = _PreparedAudio(
        stream_index=audio.index,
        path=audio_path,
        object_key=prepared_audio_key(job_id, generation_id),
        sha256=sha256,
        size_bytes=size,
    )
    return prepared, ()


def _build_manifest(
    *,
    job: ProcessingJob,
    generation_id: UUID,
    source_key: str,
    source_version_id: str | None,
    info: VideoInfo,
    processed_range: TimeRange,
    execution: VideoAnalysisExecution,
    visual_enabled: bool,
    video_stream_index: int | None,
    prepared_audio: _PreparedAudio | None,
    local_frames: LocalPreparedFrames,
    gaps: tuple[AnalysisGap, ...],
) -> PreparedVideoManifest:
    frames = tuple(
        PreparedFrame(
            index=frame.index,
            timestamp_ms=frame.timestamp_ms,
            object_key=prepared_frame_key(job.id, generation_id, frame.index),
            sha256=frame.sha256,
            size_bytes=frame.path.stat().st_size,
            width=frame.width,
            height=frame.height,
            reason=FrameSelectionReason(frame.reason),
        )
        for frame in local_frames.frames
    )

    if not frames and prepared_audio is None:
        raise UnsupportedVideoError("No usable modality in requested range")

    return PreparedVideoManifest(
        job_id=job.id,
        generation_id=generation_id,
        source_asset_id=job.asset_id,
        source_key=source_key,
        source_version_id=source_version_id,
        fingerprint=job.fingerprint,
        origin_us=info.origin_us,
        duration_ms=info.duration_ms,
        processed_range=processed_range,
        video_stream_index=video_stream_index,
        audio_stream_index=prepared_audio.stream_index if prepared_audio is not None else None,
        audio_object_key=prepared_audio.object_key if prepared_audio is not None else None,
        audio_start_ms=processed_range.start_ms if prepared_audio is not None else None,
        audio_sha256=prepared_audio.sha256 if prepared_audio is not None else None,
        audio_size_bytes=prepared_audio.size_bytes if prepared_audio is not None else None,
        frames=frames,
        candidates_count=local_frames.candidates_count,
        budget_blocked_candidates=local_frames.budget_blocked_candidates,
        selection_budget_exhausted=visual_enabled and len(frames) == execution.sampling.max_selected_frames,
        sampling_version=execution.sampling_version,
        preparation_version=execution.preparation_version,
        gaps=gaps,
    )


async def _upload_frames_parallel(
    storage: ObjectStorage,
    local_frames: LocalPreparedFrames,
    manifest: PreparedVideoManifest,
    *,
    concurrency: int = _FRAME_UPLOAD_CONCURRENCY,
) -> None:
    if not local_frames.frames:
        return

    semaphore = asyncio.Semaphore(concurrency)

    async def _upload_one(path: Path, object_key: str) -> None:
        async with semaphore:
            await upload_file(storage, path, object_key, "image/png")

    async with asyncio.TaskGroup() as group:
        for frame, ref in zip(local_frames.frames, manifest.frames, strict=True):
            group.create_task(_upload_one(frame.path, ref.object_key))


async def _upload_manifest_if_absent(
    storage: ObjectStorage,
    key: str,
    manifest: PreparedVideoManifest,
    *,
    local_frames: LocalPreparedFrames,
    prepared_audio: _PreparedAudio | None,
    max_manifest_bytes: int,
) -> bool:
    content = manifest.model_dump_json().encode("utf-8")
    if len(content) > max_manifest_bytes:
        raise VideoLimitExceededError("Preparation manifest exceeds configured limit")

    await _upload_frames_parallel(storage, local_frames, manifest)

    if prepared_audio is not None:
        await upload_file(storage, prepared_audio.path, prepared_audio.object_key, "audio/wav")

    return await storage.upload_if_absent(content, key, "application/json")


async def prepare_video(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    storage: ObjectStorage,
    prober: VideoProber,
    decoder: VideoDecoder,
    audio_extractor: SynchronizedAudioExtractor,
    selector_factory: CandidateSelectorFactory,
    run_frames: FramePreparationRunner,
    config: VideoAnalysisConfig,
) -> PreparedVideoManifest:
    """Подготовить аудио, выбрать кадры и атомарно опубликовать манифест подготовки."""

    spec, execution = _validate_job(job)

    key = preparation_manifest_key(job.id)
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
        return existing

    generation_id = uuid4()

    visual_caps: tuple[GapCapability, ...] = ("ocr", "vision")
    visual: tuple[GapCapability, ...] = tuple(cap for cap in visual_caps if getattr(spec, cap) is not None)
    best_effort = spec.failure_policy == VideoFailurePolicy.BEST_EFFORT

    async with (
        local_object(storage, source_key, version_id=source_version_id, max_bytes=config.max_source_bytes) as source,
        anyio.TemporaryDirectory(prefix="video-preparation-") as directory,
    ):
        workspace = Path(directory)
        info = await prober.probe(source)
        processed = resolve_processed_range(spec, info.duration_ms)

        if processed.end_ms is None:
            raise UnsupportedVideoError("Processed range end must be resolved")

        video_stream_index, local_frames, frame_gaps = await _prepare_visual_frames(
            source,
            workspace,
            info=info,
            processed=processed,
            capabilities=visual,
            spec=spec,
            execution=execution,
            decoder=decoder,
            selector_factory=selector_factory,
            run_frames=run_frames,
            max_frames_bytes=config.max_frames_bytes,
            best_effort=best_effort,
        )

        prepared_audio, audio_gaps = await _prepare_audio(
            source,
            workspace,
            job_id=job.id,
            generation_id=generation_id,
            info=info,
            processed=processed,
            spec=spec,
            extractor=audio_extractor,
            max_audio_bytes=config.max_audio_bytes,
            best_effort=best_effort,
        )

        manifest = _build_manifest(
            job=job,
            generation_id=generation_id,
            source_key=source_key,
            source_version_id=source_version_id,
            info=info,
            processed_range=processed,
            execution=execution,
            visual_enabled=bool(visual),
            video_stream_index=video_stream_index,
            prepared_audio=prepared_audio,
            local_frames=local_frames,
            gaps=frame_gaps + audio_gaps,
        )
        validate(manifest)

        if await _upload_manifest_if_absent(
            storage,
            key,
            manifest,
            local_frames=local_frames,
            prepared_audio=prepared_audio,
            max_manifest_bytes=config.max_manifest_bytes,
        ):
            return manifest

    if (winner := await read_manifest(storage, key, max_bytes=config.max_manifest_bytes)) is None:
        raise PreparationUnavailableError("Published preparation manifest disappeared")

    validate(winner)
    return winner


__all__ = ["prepare_video"]
