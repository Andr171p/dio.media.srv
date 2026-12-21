from collections.abc import Mapping
from functools import partial

from src.application.ocr.config import OcrConfig
from src.application.processing import operations
from src.application.transcription.config import TranscriptionConfig
from src.application.transcription.recognizer import AnySpeechRecognizer
from src.application.video_analysis.dtos import VideoAnalysisSpec
from src.application.video_analysis.operations import VIDEO_ANALYSIS_OPERATION, prepare_video_analysis
from src.application.vision.config import VisionConfig
from src.infra.aitunnel.config import AITUNNEL_PROVIDER
from src.infra.aitunnel.vision.consts import SUPPORTED_MODELS


def setup_video_analysis_operation(recognizers: Mapping[str, AnySpeechRecognizer]) -> None:
    prepare = partial(
        prepare_video_analysis,
        ocr_config=OcrConfig(),
        vision_config=VisionConfig(),
        supported_vision_models={AITUNNEL_PROVIDER: SUPPORTED_MODELS},
        transcription_config=TranscriptionConfig(),  # type: ignore[call-arg]
        recognizers=recognizers,
    )
    operations.register_operation(VIDEO_ANALYSIS_OPERATION, VideoAnalysisSpec)(prepare)


__all__ = ["VIDEO_ANALYSIS_OPERATION", "setup_video_analysis_operation"]
