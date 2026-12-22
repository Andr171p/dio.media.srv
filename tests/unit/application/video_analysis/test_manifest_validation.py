"""Гарантии валидации зафиксированного плана и опубликованного preparation manifest.

``validate_manifest`` — единственная защита от переиспользования чужого или устаревшего checkpoint:
пропущенное расхождение означает анализ кадров другого видео/версии, повторный платный inference
по несогласованным кадрам или «успешный» STRICT-результат с пробелами. ``validate_execution``
не даёт исполнить план, расходящийся со spec (лишние платные capability или превышение бюджета кадров).
"""

from typing import Any

from collections.abc import Callable
from uuid import UUID

import pytest

from src.application.ocr.dtos import OcrSpec
from src.application.transcription.dtos import TranscriptionSpec
from src.application.video.exceptions import UnsupportedVideoError
from src.application.video_analysis.dtos import (
    AnalysisGap,
    PreparedVideoManifest,
    TimeRange,
    VideoAnalysisExecution,
    VideoAnalysisSpec,
)
from src.application.video_analysis.exceptions import PreparationConflictError
from src.application.video_analysis.manifest import resolve_processed_range, validate_execution, validate_manifest
from src.application.video_analysis.types import VideoFailurePolicy
from src.application.vision.dtos import VisionSpec
from src.domain.processing import ProcessingJob

pytestmark = pytest.mark.unit

_SOURCE_KEY = "assets/demo.mp4"
_SOURCE_VERSION_ID = "v1"
_DURATION_MS = 10_000
_FRAME_LIMIT = 3

type JobFactory = Callable[..., ProcessingJob]
type ManifestFactory = Callable[..., PreparedVideoManifest]


def _full_spec(policy: VideoFailurePolicy = VideoFailurePolicy.STRICT, **overrides: Any) -> VideoAnalysisSpec:
    return VideoAnalysisSpec(
        transcription=TranscriptionSpec(),
        ocr=OcrSpec(),
        vision=VisionSpec(),
        max_visual_frames=_FRAME_LIMIT,
        failure_policy=policy,
        **overrides,
    )


def _validate(manifest: PreparedVideoManifest, job: ProcessingJob) -> None:
    validate_manifest(
        manifest,
        job,
        VideoAnalysisSpec.model_validate(job.spec),
        VideoAnalysisExecution.model_validate(job.execution),
        source_key=_SOURCE_KEY,
        source_version_id=_SOURCE_VERSION_ID,
    )


def _gap(capability: str, reason: str = "missing") -> AnalysisGap:
    return AnalysisGap(start_ms=0, end_ms=_DURATION_MS, capability=capability, reason=reason)


@pytest.fixture
def strict_job(make_video_job: JobFactory) -> ProcessingJob:
    return make_video_job(_full_spec())


@pytest.fixture
def best_effort_job(make_video_job: JobFactory) -> ProcessingJob:
    return make_video_job(_full_spec(VideoFailurePolicy.BEST_EFFORT))


@pytest.fixture
def baseline(strict_job: ProcessingJob, make_manifest: ManifestFactory) -> PreparedVideoManifest:
    return make_manifest(strict_job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)


def test_valid_manifest_passes(baseline: PreparedVideoManifest, strict_job: ProcessingJob) -> None:
    _validate(baseline, strict_job)


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"fingerprint": "foreign-fingerprint"}, id="fingerprint"),
        pytest.param({"source_version_id": "v2"}, id="source_version_id"),
        pytest.param({"source_version_id": None}, id="source_version_id_missing"),
        pytest.param({"source_key": "assets/other.mp4"}, id="source_key"),
        pytest.param({"job_id": UUID(int=1)}, id="job_id"),
        pytest.param({"source_asset_id": UUID(int=2)}, id="source_asset_id"),
        pytest.param({"sampling_version": "999"}, id="sampling_version"),
        pytest.param({"preparation_version": "999"}, id="preparation_version"),
    ],
)
def test_manifest_is_rejected_when_identity_differs_from_job(
    update: dict[str, Any],
    baseline: PreparedVideoManifest,
    strict_job: ProcessingJob,
) -> None:
    manifest = baseline.model_copy(update=update)

    with pytest.raises(PreparationConflictError, match="identity mismatch"):
        _validate(manifest, strict_job)


def test_manifest_is_rejected_when_processed_range_is_not_full_duration(
    baseline: PreparedVideoManifest,
    strict_job: ProcessingJob,
) -> None:
    manifest = baseline.model_copy(update={"processed_range": TimeRange(start_ms=0, end_ms=5_000)})

    with pytest.raises(PreparationConflictError, match="range mismatch"):
        _validate(manifest, strict_job)


def test_manifest_is_rejected_when_processed_range_ignores_requested_time_range(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
) -> None:
    job = make_video_job(_full_spec(time_range=TimeRange(start_ms=2_000, end_ms=6_000)))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)

    with pytest.raises(PreparationConflictError, match="range mismatch"):
        _validate(manifest, job)


def test_manifest_passes_when_processed_range_matches_requested_time_range(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
) -> None:
    requested = TimeRange(start_ms=2_000, end_ms=6_000)
    job = make_video_job(_full_spec(time_range=requested))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID).model_copy(
        update={"processed_range": requested},
    )

    _validate(manifest, job)


def test_manifest_is_rejected_when_video_stream_differs_from_pinned_index(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
) -> None:
    job = make_video_job(_full_spec(video_stream_index=1))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)

    with pytest.raises(PreparationConflictError, match="Video stream mismatch"):
        _validate(manifest, job)


def test_manifest_is_rejected_when_audio_stream_differs_from_pinned_index(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
) -> None:
    job = make_video_job(_full_spec(audio_stream_index=2))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)

    with pytest.raises(PreparationConflictError, match="Audio stream mismatch"):
        _validate(manifest, job)


def test_manifest_is_rejected_when_visual_capabilities_have_no_video_stream(
    baseline: PreparedVideoManifest,
    strict_job: ProcessingJob,
) -> None:
    manifest = baseline.model_copy(update={"video_stream_index": None})

    with pytest.raises(PreparationConflictError, match="capabilities stream mismatch"):
        _validate(manifest, strict_job)


def test_manifest_is_rejected_when_video_stream_present_without_visual_capabilities(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
) -> None:
    job = make_video_job(VideoAnalysisSpec(transcription=TranscriptionSpec(), vision=None))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID).model_copy(
        update={"video_stream_index": 0},
    )

    with pytest.raises(PreparationConflictError, match="capabilities stream mismatch"):
        _validate(manifest, job)


def test_manifest_is_rejected_when_audio_prepared_without_transcription(
    make_video_job: JobFactory,
    make_manifest: ManifestFactory,
    baseline: PreparedVideoManifest,
) -> None:
    job = make_video_job(VideoAnalysisSpec(ocr=OcrSpec(), vision=VisionSpec(), max_visual_frames=_FRAME_LIMIT))
    manifest = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID).model_copy(
        update={"audio_object_key": baseline.audio_object_key},
    )

    with pytest.raises(PreparationConflictError, match="Unexpected prepared audio"):
        _validate(manifest, job)


@pytest.mark.parametrize(
    "update",
    [
        pytest.param(
            {"frames": (), "selection_budget_exhausted": False, "gaps": (_gap("ocr"), _gap("vision"))},
            id="no_visual_frames",
        ),
        pytest.param(
            {"audio_object_key": None, "gaps": (_gap("transcription"),)},
            id="missing_audio",
        ),
    ],
)
def test_strict_manifest_is_rejected_when_it_contains_gaps(
    update: dict[str, Any],
    baseline: PreparedVideoManifest,
    strict_job: ProcessingJob,
) -> None:
    manifest = baseline.model_copy(update=update)

    with pytest.raises(PreparationConflictError, match="Strict preparation cannot contain gaps"):
        _validate(manifest, strict_job)


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"audio_object_key": None}, id="missing_audio_without_transcription_gap"),
        pytest.param({"frames": (), "gaps": (_gap("ocr"),)}, id="no_frames_without_vision_gap"),
        pytest.param({"gaps": (_gap("ocr"),)}, id="gap_for_capability_with_frames"),
        pytest.param({"gaps": (_gap("transcription"),)}, id="gap_for_prepared_audio"),
    ],
)
def test_best_effort_manifest_is_rejected_when_gaps_do_not_match_missing_modalities(
    update: dict[str, Any],
    best_effort_job: ProcessingJob,
    make_manifest: ManifestFactory,
) -> None:
    valid = make_manifest(best_effort_job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)
    manifest = valid.model_copy(update=update)

    with pytest.raises(PreparationConflictError, match="gaps mismatch"):
        _validate(manifest, best_effort_job)


@pytest.mark.parametrize(
    "update",
    [
        pytest.param({"audio_object_key": None, "gaps": (_gap("transcription"),)}, id="missing_audio"),
        pytest.param({"frames": (), "gaps": (_gap("ocr"), _gap("vision"))}, id="no_visual_frames"),
    ],
)
def test_best_effort_manifest_passes_when_gaps_describe_missing_modalities(
    update: dict[str, Any],
    best_effort_job: ProcessingJob,
    make_manifest: ManifestFactory,
) -> None:
    valid = make_manifest(best_effort_job, source_key=_SOURCE_KEY, source_version_id=_SOURCE_VERSION_ID)
    manifest = valid.model_copy(update=update)

    _validate(manifest, best_effort_job)


def test_manifest_passes_when_frame_limit_reached_with_exhausted_flag(
    strict_job: ProcessingJob,
    make_manifest: ManifestFactory,
) -> None:
    manifest = make_manifest(
        strict_job,
        source_key=_SOURCE_KEY,
        source_version_id=_SOURCE_VERSION_ID,
        frames_count=_FRAME_LIMIT,
    ).model_copy(update={"selection_budget_exhausted": True})

    _validate(manifest, strict_job)


@pytest.mark.parametrize(
    ("frames_count", "exhausted"),
    [
        pytest.param(_FRAME_LIMIT, False, id="limit_reached_without_flag"),
        pytest.param(_FRAME_LIMIT + 1, True, id="limit_exceeded"),
    ],
)
def test_manifest_is_rejected_when_frame_budget_invariant_is_violated(
    frames_count: int,
    exhausted: bool,
    strict_job: ProcessingJob,
    make_manifest: ManifestFactory,
) -> None:
    valid = make_manifest(
        strict_job,
        source_key=_SOURCE_KEY,
        source_version_id=_SOURCE_VERSION_ID,
        frames_count=frames_count,
    )
    manifest = valid.model_copy(update={"selection_budget_exhausted": exhausted})

    with pytest.raises(PreparationConflictError, match="frame budget mismatch"):
        _validate(manifest, strict_job)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "BUG: manifest.py:103 checks selection_budget_exhausted only when frames == limit; "
        "a flag set below the limit is accepted although _build_manifest never produces it"
    ),
)
def test_manifest_is_rejected_when_exhausted_flag_set_below_frame_limit(
    baseline: PreparedVideoManifest,
    strict_job: ProcessingJob,
) -> None:
    manifest = baseline.model_copy(update={"selection_budget_exhausted": True})

    with pytest.raises(PreparationConflictError, match="frame budget mismatch"):
        _validate(manifest, strict_job)


def test_planned_execution_passes(strict_job: ProcessingJob) -> None:
    spec = VideoAnalysisSpec.model_validate(strict_job.spec)
    execution = VideoAnalysisExecution.model_validate(strict_job.execution)

    validate_execution(spec, execution)


@pytest.mark.parametrize("capability", ["transcription", "ocr", "vision"])
def test_execution_is_rejected_when_requested_capability_is_not_planned(
    capability: str,
    strict_job: ProcessingJob,
) -> None:
    spec = VideoAnalysisSpec.model_validate(strict_job.spec)
    execution = VideoAnalysisExecution.model_validate(strict_job.execution).model_copy(update={capability: None})

    with pytest.raises(PreparationConflictError, match="capability mismatch"):
        validate_execution(spec, execution)


@pytest.mark.parametrize("capability", ["transcription", "ocr"])
def test_execution_is_rejected_when_it_plans_unrequested_capability(
    capability: str,
    strict_job: ProcessingJob,
) -> None:
    spec = VideoAnalysisSpec.model_validate(strict_job.spec).model_copy(update={capability: None})
    execution = VideoAnalysisExecution.model_validate(strict_job.execution)

    with pytest.raises(PreparationConflictError, match="capability mismatch"):
        validate_execution(spec, execution)


def test_execution_is_rejected_when_frame_budget_exceeds_spec(strict_job: ProcessingJob) -> None:
    spec = VideoAnalysisSpec.model_validate(strict_job.spec)
    planned = VideoAnalysisExecution.model_validate(strict_job.execution)
    sampling = planned.sampling.model_copy(update={"max_selected_frames": _FRAME_LIMIT + 1})
    execution = planned.model_copy(update={"sampling": sampling})

    with pytest.raises(PreparationConflictError, match="frame budget"):
        validate_execution(spec, execution)


@pytest.mark.parametrize(
    "requested",
    [
        pytest.param(TimeRange(start_ms=0, end_ms=_DURATION_MS + 1), id="end_after_duration"),
        pytest.param(TimeRange(start_ms=_DURATION_MS), id="start_at_duration"),
        pytest.param(TimeRange(start_ms=_DURATION_MS + 1_000), id="start_after_duration"),
    ],
)
def test_processed_range_is_unsupported_when_outside_media_duration(requested: TimeRange) -> None:
    spec = _full_spec(time_range=requested)

    with pytest.raises(UnsupportedVideoError, match="outside media duration"):
        resolve_processed_range(spec, _DURATION_MS)


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        pytest.param(None, TimeRange(start_ms=0, end_ms=_DURATION_MS), id="default_full_duration"),
        pytest.param(TimeRange(start_ms=2_000), TimeRange(start_ms=2_000, end_ms=_DURATION_MS), id="open_end"),
        pytest.param(
            TimeRange(start_ms=0, end_ms=_DURATION_MS),
            TimeRange(start_ms=0, end_ms=_DURATION_MS),
            id="end_equals_duration",
        ),
    ],
)
def test_processed_range_resolves_open_end_to_media_duration(requested: TimeRange | None, expected: TimeRange) -> None:
    spec = _full_spec(time_range=requested)

    resolved = resolve_processed_range(spec, _DURATION_MS)

    assert resolved == expected
