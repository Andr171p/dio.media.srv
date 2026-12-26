from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

from src.application.processing.dtos import ProcessingResult, ProcessingSpec
from src.domain.assets import AssetRef

from .consts import MAX_EXTRACT_TIMESTAMPS


def _canonicalize_timestamps(timestamps: tuple[int, ...]) -> tuple[int, ...]:
    """Сортировка и дедупликация входных timestamps."""

    unique = tuple(sorted(set(timestamps)))

    if not (1 <= len(unique) <= MAX_EXTRACT_TIMESTAMPS):
        raise ValueError(f"Expected 1..{MAX_EXTRACT_TIMESTAMPS} unique timestamps")

    return unique


CanonicalTimestamps = Annotated[tuple[NonNegativeInt, ...], AfterValidator(_canonicalize_timestamps)]


class ExtractFramesSpec(ProcessingSpec):
    timestamps_ms: CanonicalTimestamps
    video_frame_index: NonNegativeInt | None = None
    max_side: int = Field(default=1920, ge=256, le=4096)
    format: Literal["png", "jpeg"] = "jpeg"


class ExtractedFrame(BaseModel):
    """Один извлечённый кадр.

    ``requested_ms`` и ``actual_ms`` нужны, так как в записях демонстрации экрана (Zoom, OBS, WebRTC, ...)
    расстояние между ключевыми кадрами (GOP) часто составляет 5-10 секунд (150-300 кадров).

    Пока экран статичен 8 секунд, в потоке есть кадр на 100.0s и следующий только на 108.0s.
    Если запрошен кадр на 103.0s, на экране в этот момент был кадр 100.0s!
    Если брать первый кадр >= 103.0s, мы прыгнем в будущее на 108.0s (где вкладку уже закрыли).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    requested_ms: NonNegativeInt
    actual_ms: NonNegativeInt
    artifact: AssetRef

    width: PositiveInt
    height: PositiveInt


class ExtractFramesResult(ProcessingResult):
    duration_ms: PositiveInt
    frames: tuple[ExtractedFrame, ...]
