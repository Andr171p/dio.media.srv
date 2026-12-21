"""Регистрация и планирование входных данных для OCR."""

from src.application.inference import ModelRef
from src.domain.assets import Asset
from src.domain.processing import JsonObject

from .config import OcrConfig
from .dtos import OcrExecution, OcrSpec
from .exceptions import UnsupportedOcrConfigurationError, UnsupportedOcrInputError
from .types import OcrMode

OCR_OPERATION = "ocr"

SUPPORTED_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/bmp", "image/tiff"})


def _resolve_ocr_model(mode: OcrMode, config: OcrConfig) -> ModelRef:
    match mode:
        case OcrMode.FAST:
            return config.fast_model
        case OcrMode.ACCURACY:
            return config.accuracy_model

    raise UnsupportedOcrConfigurationError(f"Unsupported mode: {mode}")


def plan_ocr(spec: OcrSpec, *, config: OcrConfig) -> OcrExecution:
    """Формирует зафиксированный план OCR без привязки к MIME исходного ``Asset``."""

    model = _resolve_ocr_model(spec.mode, config)
    return OcrExecution(model=model)


def prepare_ocr(asset: Asset, spec: OcrSpec, *, config: OcrConfig) -> JsonObject:
    meta = asset.meta

    if meta is None:
        raise UnsupportedOcrInputError("Asset metadata is missing")

    if meta.content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedOcrInputError(f"Unsupported OCR input: {meta.content_type}")

    return plan_ocr(spec, config=config).model_dump(mode="json")


__all__ = ["OCR_OPERATION", "plan_ocr", "prepare_ocr"]
