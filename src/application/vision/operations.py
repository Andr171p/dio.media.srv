from collections.abc import Collection, Mapping

from src.domain.assets import Asset
from src.domain.processing import JsonObject

from .config import VisionConfig
from .dtos import VisionExecution, VisionSpec
from .exceptions import UnsupportedVisionConfigurationError, UnsupportedVisionInputError
from .prompts import DEFAULT_VISION_PROMPT, VISION_PROMPT_VERSION

VISION_OPERATION = "vision"

SUPPORTED_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/bmp", "image/tiff"})


def plan_vision(
    spec: VisionSpec,
    *,
    config: VisionConfig,
    supported_models: Mapping[str, Collection[str]],
) -> VisionExecution:
    """Формирует зафиксированный план Vision без привязки к MIME исходного ``Asset``."""

    profile = config.resolve(spec.mode)
    model = profile.model

    if model.id not in supported_models.get(model.provider, ()):
        raise UnsupportedVisionConfigurationError(f"Unsupported vision model: {model.provider}/{model.id}")

    return VisionExecution(
        model=model,
        prompt_version=VISION_PROMPT_VERSION,
        prompt=spec.prompt or DEFAULT_VISION_PROMPT,
        max_output_tokens=profile.max_output_tokens,
        max_image_side=profile.max_image_side,
    )


def prepare_vision(
    asset: Asset,
    spec: VisionSpec,
    *,
    config: VisionConfig,
    supported_models: Mapping[str, Collection[str]],
) -> JsonObject:
    if asset.meta is None:
        raise UnsupportedVisionInputError("Asset metadata is missing")

    if asset.meta.content_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedVisionInputError(f"Unsupported vision input: {asset.meta.content_type}")

    return plan_vision(spec, config=config, supported_models=supported_models).model_dump(mode="json")


__all__ = ["VISION_OPERATION", "plan_vision", "prepare_vision"]
