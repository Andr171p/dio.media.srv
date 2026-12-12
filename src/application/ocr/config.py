from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.application.inference import ModelRef


class OcrConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OCR_", env_nested_delimiter="__", frozen=True)

    fast_model: ModelRef = Field(
        default_factory=lambda: ModelRef(provider="rapidocr", id="ppocrv5-eslav-mobile-r1"),
        description="Приоритет скорости и стоимости обработки",
    )
    accuracy_model: ModelRef = Field(
        default_factory=lambda: ModelRef(provider="yandex_cloud", id="page"),
        description="Приоритет полноты и качества распознавания",
    )
