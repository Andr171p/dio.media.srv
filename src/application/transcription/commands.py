from collections.abc import Mapping

from src.domain.assets import Asset
from src.domain.processing.types import JsonObject

from .config import TranscriptionConfig
from .dtos import TranscriptionSpec
from .exceptions import TranscriptionProviderUnavailableError
from .recognizer import SpeechRecognizer
from .routing import TranscriptionRoute, resolve_transcription_route


def _build_recognition_spec(spec: TranscriptionSpec, route: TranscriptionRoute) -> TranscriptionSpec:
    needs_word_timestamps = route.chunking is not None and route.chunking.overlap_ms > 0
    return spec.model_copy(update={"word_timestamps": spec.word_timestamps or needs_word_timestamps})


def prepare_transcription(
    _asset: Asset,
    spec: TranscriptionSpec,
    *,
    config: TranscriptionConfig,
    recognizers: Mapping[str, SpeechRecognizer],
) -> JsonObject:
    route = resolve_transcription_route(spec, config)

    if (recognizer := recognizers.get(route.model.provider)) is None:
        raise TranscriptionProviderUnavailableError(route.model.provider)

    recognizer.validate(_build_recognition_spec(spec, route), model=route.model.id)

    return route.model_dump(mode="json")
