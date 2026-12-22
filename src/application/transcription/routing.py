from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.application.audio.config import AudioChunkingConfig
from src.application.inference.dtos import InferenceTarget, ModelRef

from .config import TranscriptionConfig
from .dtos import RecognitionTarget, RecognitionTask, TranscriptionSpec
from .exceptions import UnsupportedTranscriptionConfigurationError
from .types import RecognitionMode, TranscriptionProfile


class TranscriptionRoute(BaseModel):
    """Зафиксированная конфигурация выполнения транскрибации."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: ModelRef
    mode: RecognitionMode
    chunking: AudioChunkingConfig | None = Field(default=None, description="Настройки разбиения аудио")


def resolve_transcription_route(spec: TranscriptionSpec, config: TranscriptionConfig) -> TranscriptionRoute:
    """Разрешает режим и профиль транскрибации на основе переданного спека и конфигурации."""

    match spec.profile:
        case TranscriptionProfile.FAST:
            if spec.diarization:
                raise UnsupportedTranscriptionConfigurationError("Fast profile does not support diarization")

            # DIRECT-провайдеры ограничивают размер файла (whisper: 25 MB ≈ 13 мин WAV 16 кГц моно).
            # Без overlap склейка не требует word timestamps, которые есть не у всех fast-моделей.
            return TranscriptionRoute(
                model=config.fast_model,
                mode=RecognitionMode.DIRECT,
                chunking=config.chunking.model_copy(update={"overlap_ms": 0}),
            )

        case TranscriptionProfile.ACCURATE:
            return TranscriptionRoute(
                model=config.accurate_model,
                mode=RecognitionMode.ASYNC,
                chunking=config.chunking,
            )

    raise UnsupportedTranscriptionConfigurationError(f"Unsupported profile: {spec.profile}")


def build_recognition_spec(spec: TranscriptionSpec, route: TranscriptionRoute) -> TranscriptionSpec:
    needs_word_timestamps = route.chunking is not None and route.chunking.overlap_ms > 0
    return spec.model_copy(update={"word_timestamps": spec.word_timestamps or needs_word_timestamps})


def build_recognition_task(
    *,
    job_id: UUID,
    step: str,
    chunk_target: RecognitionTarget,
    spec: TranscriptionSpec,
    route: TranscriptionRoute,
    attempt: int = 1,
    max_source_bytes: int | None = None,
) -> RecognitionTask:
    return RecognitionTask(
        target=InferenceTarget(
            job_id=job_id,
            step=step,
            model=route.model,
            source_key=chunk_target.object_key,
            attempt=attempt,
        ),
        chunk_target=chunk_target,
        spec=build_recognition_spec(spec, route),
        max_source_bytes=max_source_bytes,
    )


__all__ = ["TranscriptionRoute", "build_recognition_spec", "build_recognition_task", "resolve_transcription_route"]
