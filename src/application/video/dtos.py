from typing import Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from .types import FrameSelectionReason


class SamplingPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid",)

    candidate_interval_ms: int = Field(
        ge=100,
        le=10_000,
        description="Интервал проверки кадров-кандидатов, мс.",
    )
    min_selection_interval_ms: int = Field(
        ge=0,
        le=60_000,
        description="Минимальный интервал между выбранными кадрами, мс.",
    )
    refresh_interval_ms: int = Field(
        ge=1000,
        le=300_000,
        description="Максимальный интервал до принудительного выбора кадра, мс.",
    )
    thumbnail_side: int = Field(
        default=384,
        ge=128,
        le=1024,
        description="Размер стороны миниатюры для анализа изменений, пикс.",
    )
    tile_size: int = Field(
        default=16,
        ge=8,
        le=64,
        description="Размер стороны тайла при оценке локальных изменений, пикс.",
    )
    global_change_threshold: float = Field(
        gt=0,
        le=1,
        allow_inf_nan=False,
        description="Порог глобального изменения кадра для его выбора (0..1].",
    )
    local_change_threshold: float = Field(
        gt=0,
        le=1,
        allow_inf_nan=False,
        description="Порог локального изменения в тайле для выбора кадра (0..1].",
    )
    max_selected_frames: int = Field(
        ge=1,
        le=10_000,
        description="Максимальное количество выбранных кадров.",
    )

    @model_validator(mode="after")
    def validate_policy(self) -> Self:
        if self.refresh_interval_ms < max(self.candidate_interval_ms, self.min_selection_interval_ms):
            raise ValueError("Refresh interval is inconsistent with sampling intervals")

        if self.tile_size > self.thumbnail_side:
            raise ValueError("Tile size exceeds thumbnail dimensions")

        return self


class FrameSignature(BaseModel):
    """Уменьшенное RGB-представление кадра (небольшой буфер)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    width: PositiveInt = Field(description="Ширина миниатюры, пикс.")
    height: PositiveInt = Field(description="Высота миниатюры, пикс.")

    source_width: PositiveInt = Field(description="Ширина исходного кадра, пикс.")
    source_height: PositiveInt = Field(description="Высота исходного кадра, пикс.")

    rgb: bytes = Field(description="Сырые RGB-байты (3 байта на пиксель).")

    @model_validator(mode="after")
    def validate_rgb_length(self) -> Self:
        if len(self.rgb) != self.width * self.height * 3:
            raise ValueError("Invalid RGB signature")

        return self


class FrameDifference(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    global_score: float = Field(
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Оценка глобального изменения кадра [0..1].",
    )
    local_score: float = Field(
        ge=0,
        le=1,
        allow_inf_nan=False,
        description="Оценка локального изменения в тайле [0..1].",
    )
    geometry_changed: bool = Field(
        default=False,
        description="Изменилось ли разрешение или геометрия кадра.",
    )


class FrameSelection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: FrameSelectionReason | None = Field(
        default=None,
        description="Причина выбора кадра; None, если кадр пропущен.",
    )
    budget_exhausted: bool = Field(default=False, description="Достигнут ли лимит выбранных кадров")

    @property
    def selected(self) -> bool:
        return self.reason is not None
