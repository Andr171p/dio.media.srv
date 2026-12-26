"""Регистрация и планирование выполнения для ``frame_extraction``."""

from src.application.video.consts import SUPPORTED_CONTENT_TYPES
from src.domain.assets import Asset
from src.domain.processing import JsonObject

from .consts import EXTRACTION_VERSION, FRAME_EXTRACTION_OPERATION
from .dtos import ExtractFramesExecution, ExtractFramesSpec
from .exceptions import UnsupportedVideoInputError


def plan_extract_frames(_spec: ExtractFramesSpec) -> ExtractFramesExecution:
    del _spec
    return ExtractFramesExecution(extraction_version=EXTRACTION_VERSION)


def prepare_extract_frames(asset: Asset, spec: ExtractFramesSpec) -> JsonObject:
    if asset.meta is None:
        raise UnsupportedVideoInputError("Asset metadata is missing")

    if asset.meta.content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedVideoInputError(f"Unsupported video input: {asset.meta.content_type}")

    return plan_extract_frames(spec).model_dump(mode="json")


__all__ = [
    "FRAME_EXTRACTION_OPERATION",
    "plan_extract_frames",
    "prepare_extract_frames",
]
