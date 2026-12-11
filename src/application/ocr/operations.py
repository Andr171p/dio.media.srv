"""Регистрация подготовки входных данных для ``ProcessingJob``."""

from src.application.processing import operations
from src.domain.assets import Asset
from src.domain.processing import JsonObject

from .dtos import OcrSpec
from .exceptions import UnsupportedOcrInputError

OCR_OPERATION = "ocr"

SUPPORTED_CONTENT_TYPES = frozenset({
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/bmp",
    "image/tiff",
})


@operations.register_operation(
    OCR_OPERATION,
    OcrSpec,
    schema_version=1,
    processor_version="1",
    result_version=1,
)
def prepare_ocr(asset: Asset, _spec: OcrSpec) -> JsonObject:
    meta = asset.meta

    if meta is None:
        raise UnsupportedOcrInputError("Asset metadata is missing")

    if meta.content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedOcrInputError(f"Unsupported OCR input: {meta.content_type}")

    return {}
