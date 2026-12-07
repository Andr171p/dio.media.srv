from pydantic import BaseModel, ConfigDict, Field

from src.application.audio.config import AudioChunkingConfig, audio_chunking_config
from src.application.inference.dtos import ModelRef
from src.application.transcription.dtos import TranscriptionProfile, TranscriptionSpec

from .config import TranscriptionConfig
from .exceptions import UnsupportedTranscriptionConfigurationError
from .recognizer import RecognitionMode


class TranscriptionRoute(BaseModel):
    """Зафиксированная конфигурация выполнения транскрибации."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: ModelRef
    mode: RecognitionMode
    chunking: AudioChunkingConfig | None = Field(default=None, description="Настройки разбиения аудио")


def resolve_transcription_route(spec: TranscriptionSpec, config: TranscriptionConfig) -> TranscriptionRoute:
    """Разрешает режим и профиль транскрибации на основе переданного спека и конфигурации."""

    match TranscriptionProfile:
        case TranscriptionProfile.FAST:
            if spec.diarization:
                raise UnsupportedTranscriptionConfigurationError("Fast profile does not support diarization")

            return TranscriptionRoute(model=config.fast_model, mode=...)

        case TranscriptionProfile.ACCURATE:
            return TranscriptionRoute(model=config.accurate_model, mode=..., chunking=audio_chunking_config)

    raise UnsupportedTranscriptionConfigurationError(f"Unsupported profile: {spec.profile}")


__all__ = ["TranscriptionRoute", "resolve_transcription_route"]
