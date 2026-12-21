from functools import partial

from src.application.processing import operations
from src.application.vision.config import VisionConfig
from src.application.vision.dtos import VisionSpec
from src.application.vision.operations import VISION_OPERATION, prepare_vision
from src.infra.aitunnel.config import AITUNNEL_PROVIDER
from src.infra.aitunnel.vision.consts import SUPPORTED_MODELS


def setup_vision_operation() -> None:
    prepare = partial(
        prepare_vision,
        config=VisionConfig(),
        supported_models={AITUNNEL_PROVIDER: SUPPORTED_MODELS},
    )
    operations.register_operation(VISION_OPERATION, VisionSpec)(prepare)


__all__ = ["VISION_OPERATION", "setup_vision_operation"]
