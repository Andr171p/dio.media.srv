"""Валидация, чтение и восстановление checkpoint."""

from collections.abc import Mapping

from ddf.application.storage import ObjectStorage, read_bytes
from pydantic import ValidationError

from src.application.video.exceptions import UnsupportedVideoError
from src.domain.processing import ProcessingJob

from .dtos import PreparedVideoManifest, TimeRange, VideoAnalysisExecution, VideoAnalysisSpec
from .exceptions import PreparationConflictError, PreparationUnavailableError
from .keys import preparation_manifest_key
from .types import VideoFailurePolicy

_CAPABILITIES = ("transcription", "ocr", "vision")
VISUAL_CAPABILITIES = frozenset({"ocr", "vision"})


def validate_execution(spec: VideoAnalysisSpec, execution: VideoAnalysisExecution) -> None:
    operations = (
        (spec.transcription, execution.transcription),
        (spec.ocr, execution.ocr),
        (spec.vision, execution.vision),
    )

    if any((requested is None) != (resolved is None) for requested, resolved in operations):
        raise PreparationConflictError("Spec and execution capability mismatch")

    if spec.max_visual_frames is not None and execution.sampling.max_selected_frames > spec.max_visual_frames:
        raise PreparationConflictError("Execution exceeds requested frame budget")


def resolve_processed_range(spec: VideoAnalysisSpec, duration_ms: int) -> TimeRange:
    """Разрешение временного диапазона."""

    requested = spec.time_range or TimeRange()
    end_ms = duration_ms if requested.end_ms is None else requested.end_ms

    if not requested.start_ms < end_ms <= duration_ms:
        raise UnsupportedVideoError("Requested range outside media duration")

    return TimeRange(start_ms=requested.start_ms, end_ms=end_ms)


def _is_missing_object(error: Exception) -> bool:
    """Временный helper, так как DDF пока не отдаёт application error от метода ``download_stream``."""

    current: BaseException | None = error
    seen: set[int] = set()

    while current is not None and id(current) not in seen:
        seen.add(id(current))

        if isinstance(current, FileNotFoundError):
            return True

        response = getattr(current, "response", None)

        if isinstance(response, Mapping):
            details = response.get("Error")

            if isinstance(details, Mapping) and details.get("Code") == "NoSuchKey":
                return True

        current = current.__cause__

    return False


async def read_manifest(storage: ObjectStorage, key: str, *, max_bytes: int) -> PreparedVideoManifest | None:
    try:
        content = await read_bytes(storage, key, max_bytes=max_bytes)
    except Exception as exc:
        if _is_missing_object(exc):
            return None

        raise

    try:
        return PreparedVideoManifest.model_validate_json(content)
    except ValidationError:
        raise PreparationConflictError("Invalid published preparation manifest") from None


def enabled_capabilities(spec: VideoAnalysisSpec) -> tuple[str, ...]:
    return tuple(cap for cap in _CAPABILITIES if getattr(spec, cap) is not None)


def _validate_manifest_streams(
    manifest: PreparedVideoManifest,
    spec: VideoAnalysisSpec,
    *,
    has_visual: bool,
    has_transcription: bool,
) -> None:
    if spec.video_stream_index is not None and manifest.video_stream_index != spec.video_stream_index:
        raise PreparationConflictError("Video stream mismatch")

    if spec.audio_stream_index is not None and manifest.audio_stream_index != spec.audio_stream_index:
        raise PreparationConflictError("Audio stream mismatch")

    if (manifest.video_stream_index is not None) != has_visual:
        raise PreparationConflictError("Preparation capabilities stream mismatch")

    if not has_transcription and manifest.audio_object_key is not None:
        raise PreparationConflictError("Unexpected prepared audio")


def _validate_manifest_gaps_and_budget(
    manifest: PreparedVideoManifest,
    spec: VideoAnalysisSpec,
    execution: VideoAnalysisExecution,
    *,
    visual: set[str],
    has_transcription: bool,
) -> None:
    expected_gaps = set(visual) if not manifest.frames else set()

    if has_transcription and manifest.audio_object_key is None:
        expected_gaps.add("transcription")

    if {gap.capability for gap in manifest.gaps} != expected_gaps:
        raise PreparationConflictError("Preparation gaps mismatch")

    if expected_gaps and spec.failure_policy == VideoFailurePolicy.STRICT:
        raise PreparationConflictError("Strict preparation cannot contain gaps")

    limit = execution.sampling.max_selected_frames
    frames_count = len(manifest.frames)

    if frames_count > limit or (frames_count == limit and manifest.selection_budget_exhausted != bool(visual)):
        raise PreparationConflictError("Preparation frame budget mismatch")


def validate_manifest(
    manifest: PreparedVideoManifest,
    job: ProcessingJob,
    spec: VideoAnalysisSpec,
    execution: VideoAnalysisExecution,
    *,
    source_key: str,
    source_version_id: str | None,
) -> None:
    """Валидация восстановленного manifest."""

    expected = {
        "job_id": job.id,
        "source_asset_id": job.asset_id,
        "source_key": source_key,
        "source_version_id": source_version_id,
        "fingerprint": job.fingerprint,
        "sampling_version": execution.sampling_version,
        "preparation_version": execution.preparation_version,
    }

    if any(getattr(manifest, k) != v for k, v in expected.items()):
        raise PreparationConflictError("Preparation identity mismatch")

    if manifest.processed_range != resolve_processed_range(spec, manifest.duration_ms):
        raise PreparationConflictError("Preparation range mismatch")

    enabled = set(enabled_capabilities(spec))
    visual = enabled & VISUAL_CAPABILITIES
    has_transcription = "transcription" in enabled

    _validate_manifest_streams(manifest, spec, has_visual=bool(visual), has_transcription=has_transcription)
    _validate_manifest_gaps_and_budget(manifest, spec, execution, visual=visual, has_transcription=has_transcription)


async def load_prepared_video(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    storage: ObjectStorage,
    max_bytes: int = 8 * 1024**2,
) -> PreparedVideoManifest:
    """Загружает только зафиксированный и проверенный манифест, не выполняет подготовительные действия."""

    if job.operation != "video_analysis":
        raise PreparationConflictError("Unexpected processing operation")

    spec = VideoAnalysisSpec.model_validate(job.spec)
    execution = VideoAnalysisExecution.model_validate(job.execution)
    validate_execution(spec, execution)

    if (manifest := await read_manifest(storage, preparation_manifest_key(job.id), max_bytes=max_bytes)) is None:
        raise PreparationUnavailableError("Preparation manifest is unavailable")

    validate_manifest(manifest, job, spec, execution, source_key=source_key, source_version_id=source_version_id)
    return manifest
