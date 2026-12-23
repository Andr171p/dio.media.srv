"""Настройки моделей и вычислений."""

from typing import Annotated

from pathlib import Path

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

Probability = Annotated[float, Field(ge=0, le=1)]


class RapidOcrConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAPID_OCR_")

    model_dir: Path = Path("/opt/models/rapidocr")

    model_revision: str = "ppocrv5-eslav-mobile-r1"

    intra_op_num_threads: PositiveInt = 1
    inter_op_num_threads: PositiveInt = 1

    enable_cpu_mem_arena: bool = False

    max_side_len: int = Field(default=2560, ge=640, le=4096, multiple_of=32)

    text_score_threshold: Probability = 0.5
    detection_threshold: Probability = 0.3
    box_threshold: Probability = 0.5

    unclip_ratio: float = Field(default=1.6, gt=0, le=3)

    max_candidates: PositiveInt = 1000

    recognition_batch_size: int = Field(default=6, ge=1, le=32)
    classification_batch_size: int = Field(default=6, ge=1, le=32)

    @property
    def detection_model_path(self) -> Path:
        return self.model_dir / "det.onnx"

    @property
    def classification_model_path(self) -> Path:
        return self.model_dir / "cls.onnx"

    @property
    def recognition_model_path(self) -> Path:
        return self.model_dir / "rec.onnx"
