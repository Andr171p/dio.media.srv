from typing import cast

from decimal import Decimal

from pydantic import ValidationError

from src.application.images.dtos import PreparedImage
from src.application.inference import InferenceResponse, Usage, UsageMetric
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.ocr.dtos import OcrResult
from src.application.ocr.exceptions import (
    UnsupportedOcrConfigurationError,
    UnsupportedOcrInputError,
    UnsupportedOcrLanguageError,
)
from src.infra.providers.yandex_cloud.ocr.config import SUPPORTED_MODELS, YANDEX_PROVIDER, OcrModel, YandexOcrConfig

from .builders import map_result
from .client import YandexOcrClient
from .consts import COMMON_LANGUAGES, LATIN_CYRILLIC_LANGUAGES, SPECIALIZED_LANGUAGES

_SUPPORTED_MIME_TYPES = frozenset({"image/png", "image/jpeg"})


def _validate_image(image: PreparedImage, config: YandexOcrConfig) -> None:
    if image.mime_type not in _SUPPORTED_MIME_TYPES:
        raise UnsupportedOcrInputError(f"Unsupported OCR image type: {image.mime_type}")

    if not image.content:
        raise UnsupportedOcrInputError("OCR image content is empty")

    if image.width <= 0 or image.height <= 0:
        raise UnsupportedOcrInputError("Invalid image dimensions")

    if len(image.content) > config.max_image_bytes:
        raise UnsupportedOcrInputError(f"Image exceeds {config.max_image_bytes} bytes")

    if image.width * image.height > config.max_image_pixels:
        raise UnsupportedOcrInputError(f"Image exceeds {config.max_image_pixels} pixels")


def _validate_languages(languages: tuple[str, ...]) -> None:
    requested = set(languages)

    if not requested:
        raise UnsupportedOcrLanguageError("At least one OCR language is required")

    if requested <= LATIN_CYRILLIC_LANGUAGES:
        return

    specialized = requested - COMMON_LANGUAGES

    if len(specialized) == 1 and specialized <= SPECIALIZED_LANGUAGES:
        return

    raise UnsupportedOcrLanguageError(f"Unsupported Yandex OCR languages: {sorted(requested)}")


class YandexOcrRecognizer:
    def __init__(self, config: YandexOcrConfig) -> None:
        self._config = config
        self._client = YandexOcrClient(config)

    def validate(self, image: PreparedImage, *, model: str, languages: tuple[str, ...]) -> None:
        if model not in SUPPORTED_MODELS:
            raise UnsupportedOcrConfigurationError(f"Unsupported Yandex OCR model: {model}")

        _validate_languages(languages)
        _validate_image(image, self._config)

    async def recognize(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...],
    ) -> InferenceResponse[OcrResult]:
        self.validate(image, model=model, languages=languages)

        annotation, request_id = await self._client.recognize(
            image.content,
            image.mime_type,
            model=cast(OcrModel, model),
            languages=languages,
        )

        try:
            result = map_result(annotation, image, request_id=request_id)

        except ValidationError:
            raise ProviderError(
                YANDEX_PROVIDER,
                ProviderErrorType.INVALID_RESPONSE,
                status_code=200,
                request_id=request_id,
                code="invalid_ocr_result",
            ) from None

        return InferenceResponse(
            result=result,
            model=model,
            usage=Usage(metrics={UsageMetric.INPUT_IMAGES: Decimal(1)}),
            provider_request_id=request_id,
        )


__all__ = ["YandexOcrRecognizer"]
