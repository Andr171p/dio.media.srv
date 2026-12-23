from functools import partial

from src.application.processing import operations
from src.application.vision.config import VisionConfig
from src.application.vision.dtos import VisionSpec
from src.application.vision.operations import VISION_OPERATION, prepare_vision
from src.infra.providers.aitunnel.config import AITUNNEL_PROVIDER, SUPPORTED_VISION_MODELS


def setup_vision_operation() -> None:
    prepare = partial(
        prepare_vision,
        config=VisionConfig(),
        supported_models={AITUNNEL_PROVIDER: SUPPORTED_VISION_MODELS},
    )
    operations.register_operation(VISION_OPERATION, VisionSpec)(prepare)


__all__ = ["VISION_OPERATION", "setup_vision_operation"]
