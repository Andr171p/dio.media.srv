from typing import Annotated, Literal

from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

from src.application.processing.dtos import ProcessingResult, ProcessingSpec
from src.domain.assets import AssetRef

from .consts import MAX_EXTRACT_TIMESTAMPS

FrameImageFormat = Literal["png", "jpeg"]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def _canonicalize_timestamps(timestamps: tuple[int, ...]) -> tuple[int, ...]:
    """Сортировка и дедупликация входных timestamps."""

    unique = tuple(sorted(set(timestamps)))

    if not (1 <= len(unique) <= MAX_EXTRACT_TIMESTAMPS):
        raise ValueError(f"Expected 1..{MAX_EXTRACT_TIMESTAMPS} unique timestamps")

    return unique


CanonicalTimestamps = Annotated[tuple[NonNegativeInt, ...], AfterValidator(_canonicalize_timestamps)]


class ExtractFramesSpec(ProcessingSpec):
    timestamps_ms: CanonicalTimestamps
    video_stream_index: NonNegativeInt | None = None
    max_side: int = Field(default=1920, ge=256, le=4096)
    format: FrameImageFormat = "jpeg"


class ExtractFramesExecution(BaseModel):
    """Зафиксированные параметры извлечения, влияющие на байты результата."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    extraction_version: str
    selection: Literal["hold_last"] = "hold_last"
    jpeg_quality: int = Field(default=90, ge=1, le=100)
    jpeg_subsample: Literal["444"] = "444"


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


class ExtractedFrameRecord(BaseModel):
    """Кадр в workspace checkpoint: семантика результата плюс storage identity."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    frame: ExtractedFrame
    object_key: str
    sha256: Sha256
    size_bytes: PositiveInt


class ExtractFramesManifest(BaseModel):
    """Идемпотентный checkpoint извлечения кадров.

    Это маркер завершения внутри ``processing/{job_id}/extraction/``, а не клиентский result.
    Кадры лежат в ``processing/{job_id}/result/``, чтобы их можно было stage без копирования.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    job_id: UUID
    fingerprint: str
    source_key: str
    source_version_id: str | None
    duration_ms: PositiveInt
    video_stream_index: NonNegativeInt
    extraction_version: str
    frames: tuple[ExtractedFrameRecord, ...]
