"""Guarantees transcription routing binds profile → model/mode/chunking.

Mode is selected by profile (FAST→DIRECT, ACCURATE→ASYNC), not by provider maps.
"""

from __future__ import annotations

import pytest

from src.application.audio.config import audio_chunking_config
from src.application.inference.dtos import ModelRef
from src.application.transcription.config import TranscriptionConfig
from src.application.transcription.dtos import TranscriptionSpec
from src.application.transcription.exceptions import UnsupportedTranscriptionConfigurationError
from src.application.transcription.routing import build_recognition_spec, resolve_transcription_route
from src.application.transcription.types import RecognitionMode, TranscriptionProfile


def _config() -> TranscriptionConfig:
    return TranscriptionConfig(
        fast_model=ModelRef(provider="aitunnel", id="fast"),
        accurate_model=ModelRef(provider="yandex_cloud", id="accurate"),
    )


@pytest.mark.unit
def test_fast_profile_resolves_direct_model_with_chunking_without_overlap() -> None:
    route = resolve_transcription_route(TranscriptionSpec(profile=TranscriptionProfile.FAST), _config())

    assert route.model.id == "fast"
    assert route.mode is RecognitionMode.DIRECT
    assert route.chunking == audio_chunking_config.model_copy(update={"overlap_ms": 0})


@pytest.mark.unit
def test_build_recognition_spec_does_not_force_word_timestamps_for_fast_chunking() -> None:
    spec = TranscriptionSpec(profile=TranscriptionProfile.FAST, word_timestamps=False)
    route = resolve_transcription_route(spec, _config())

    assert build_recognition_spec(spec, route).word_timestamps is False


@pytest.mark.unit
def test_accurate_profile_resolves_async_model_with_chunking() -> None:
    route = resolve_transcription_route(TranscriptionSpec(profile=TranscriptionProfile.ACCURATE), _config())

    assert route.model.provider == "yandex_cloud"
    assert route.mode is RecognitionMode.ASYNC
    assert route.chunking == audio_chunking_config


@pytest.mark.unit
def test_fast_profile_rejects_diarization() -> None:
    spec = TranscriptionSpec(profile=TranscriptionProfile.FAST, diarization=True)

    with pytest.raises(UnsupportedTranscriptionConfigurationError, match="diarization"):
        resolve_transcription_route(spec, _config())


@pytest.mark.unit
def test_build_recognition_spec_forces_word_timestamps_when_chunk_overlap() -> None:
    spec = TranscriptionSpec(word_timestamps=False)
    route = resolve_transcription_route(
        TranscriptionSpec(profile=TranscriptionProfile.ACCURATE),
        _config(),
    )

    resolved = build_recognition_spec(spec, route)

    assert resolved.word_timestamps is True


@pytest.mark.unit
def test_build_recognition_spec_preserves_explicit_word_timestamps() -> None:
    spec = TranscriptionSpec(word_timestamps=True)
    route = resolve_transcription_route(TranscriptionSpec(profile=TranscriptionProfile.FAST), _config())

    assert build_recognition_spec(spec, route).word_timestamps is True
