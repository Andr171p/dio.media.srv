"""Регистрация и планирование выполнения для ``video_analysis``."""

from collections.abc import Collection, Mapping

from src.application.ocr.config import OcrConfig
from src.application.ocr.operations import plan_ocr
from src.application.transcription.config import TranscriptionConfig
from src.application.transcription.preparation import plan_transcription
from src.application.transcription.recognizer import AnySpeechRecognizer
from src.application.video.dtos import SamplingPolicy
from src.application.video.exceptions import UnsupportedVideoError
from src.application.vision.config import VisionConfig
from src.application.vision.operations import plan_vision
from src.domain.assets import Asset
from src.domain.processing import JsonObject

from .dtos import VideoAnalysisExecution, VideoAnalysisSpec
from .manifest import validate_execution
from .types import VideoAnalysisMode, VideoContentType

VIDEO_ANALYSIS_OPERATION = "video_analysis"

SAMPLING_VERSION = "1"
PREPARATION_VERSION = "1"
DEFAULT_COVERAGE_WINDOW_MS = 30_000

SUPPORTED_CONTENT_TYPES = frozenset(
    {
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
        "video/x-msvideo",
        "video/mp2t",
        "video/3gpp",
    }
)


def resolve_sampling_policy(spec: VideoAnalysisSpec) -> SamplingPolicy:
    """Формирует детерминированную политику отбора кадров по режиму и типу видео."""

    match spec.mode:
        case VideoAnalysisMode.FAST:
            candidate_ms, min_sel_ms, refresh_ms, default_max = 2_000, 4_000, 30_000, 120
        case VideoAnalysisMode.BALANCED:
            candidate_ms, min_sel_ms, refresh_ms, default_max = 1_000, 2_000, 15_000, 360
        case VideoAnalysisMode.ACCURACY:
            candidate_ms, min_sel_ms, refresh_ms, default_max = 500, 1_000, 10_000, 900

    match spec.content_type:
        case VideoContentType.GENERAL:
            thumbnail_side, global_thresh, local_thresh = 384, 0.12, 0.30
        case VideoContentType.SCREEN_SHARE:
            thumbnail_side, global_thresh, local_thresh = 512, 0.06, 0.15

    # noinspection PyUnboundLocalVariable
    max_frames = spec.max_visual_frames if spec.max_visual_frames is not None else default_max

    # noinspection PyUnboundLocalVariable
    return SamplingPolicy(
        candidate_interval_ms=candidate_ms,
        min_selection_interval_ms=min_sel_ms,
        refresh_interval_ms=refresh_ms,
        thumbnail_side=thumbnail_side,
        tile_size=16,
        global_change_threshold=global_thresh,
        local_change_threshold=local_thresh,
        max_selected_frames=max_frames,
    )


def plan_video_analysis(
    spec: VideoAnalysisSpec,
    *,
    ocr_config: OcrConfig,
    vision_config: VisionConfig,
    supported_vision_models: Mapping[str, Collection[str]],
    transcription_config: TranscriptionConfig,
    recognizers: Mapping[str, AnySpeechRecognizer],
) -> VideoAnalysisExecution:
    execution = VideoAnalysisExecution(
        sampling=resolve_sampling_policy(spec),
        sampling_version=SAMPLING_VERSION,
        preparation_version=PREPARATION_VERSION,
        coverage_window_ms=DEFAULT_COVERAGE_WINDOW_MS,
        transcription=(
            plan_transcription(spec.transcription, config=transcription_config, recognizers=recognizers)
            if spec.transcription is not None
            else None
        ),
        ocr=plan_ocr(spec.ocr, config=ocr_config) if spec.ocr is not None else None,
        vision=(
            plan_vision(spec.vision, config=vision_config, supported_models=supported_vision_models)
            if spec.vision is not None
            else None
        ),
    )
    validate_execution(spec, execution)
    return execution


def prepare_video_analysis(
    asset: Asset,
    spec: VideoAnalysisSpec,
    *,
    ocr_config: OcrConfig,
    vision_config: VisionConfig,
    supported_vision_models: Mapping[str, Collection[str]],
    transcription_config: TranscriptionConfig,
    recognizers: Mapping[str, AnySpeechRecognizer],
) -> JsonObject:
    if asset.meta is None:
        raise UnsupportedVideoError("Asset metadata is missing")

    if asset.meta.content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedVideoError(f"Unsupported video input: {asset.meta.content_type}")

    execution = plan_video_analysis(
        spec,
        ocr_config=ocr_config,
        vision_config=vision_config,
        supported_vision_models=supported_vision_models,
        transcription_config=transcription_config,
        recognizers=recognizers,
    )
    return execution.model_dump(mode="json")


__all__ = [
    "VIDEO_ANALYSIS_OPERATION",
    "plan_video_analysis",
    "prepare_video_analysis",
    "resolve_sampling_policy",
]
