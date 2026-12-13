"""Реализация application protocol, асинхронность."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from decimal import Decimal

from rapidocr.utils.output import RapidOCROutput

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse, Usage, UsageMetric
from src.application.ocr.dtos import OcrResult
from src.application.ocr.exceptions import (
    UnsupportedOcrConfigurationError,
    UnsupportedOcrInputError,
    UnsupportedOcrLanguageError,
)

from .builders import map_result
from .config import RapidOcrConfig
from .engine import SUPPORTED_LANGUAGES, create_engine

_OCR_MIN_IMAGE_DIMENSION = 32
_OCR_ASPECT_RATIO_LIMIT = 40


def _validate_languages(languages: tuple[str, ...]) -> None:
    if unsupported := set(languages) - SUPPORTED_LANGUAGES:
        raise UnsupportedOcrLanguageError(f"Unsupported languages: {sorted(unsupported)}")


def _validate_image(image: PreparedImage) -> None:
    short_side = min(image.width, image.height)
    long_side = max(image.width, image.height)

    if short_side < _OCR_MIN_IMAGE_DIMENSION:
        raise UnsupportedOcrInputError("Image dimensions are too small for OCR")

    if long_side / short_side > _OCR_ASPECT_RATIO_LIMIT:
        raise UnsupportedOcrInputError("Image aspect ratio exceeds OCR limits")


class RapidOcrRecognizer:
    def __init__(self, config: RapidOcrConfig, *, executor: ThreadPoolExecutor) -> None:
        self._config = config
        self._engine = create_engine(config)

        self._executor = executor
        self._slot = asyncio.Lock()

    def validate(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...],
    ) -> None:
        if model != self._config.model_revision:
            raise UnsupportedOcrConfigurationError(f"RapidOCR model is not loaded: {model}")

        _validate_languages(languages)
        _validate_image(image)

    async def recognize(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...],
    ) -> InferenceResponse[OcrResult]:
        if model != self._config.model_revision:
            raise UnsupportedOcrConfigurationError(f"RapidOCR model is not loaded: {model}")

        _validate_languages(languages)
        _validate_image(image)

        await self._slot.acquire()

        try:
            loop = asyncio.get_running_loop()
            context = copy_context()

            future = loop.run_in_executor(self._executor, context.run, self._recognize_sync, image)
        except BaseException:
            self._slot.release()
            raise

        future.add_done_callback(self._on_recognition_done)

        return await asyncio.shield(future)

    def _on_recognition_done(self, future: asyncio.Future[InferenceResponse[OcrResult]]) -> None:
        self._slot.release()

        if not future.cancelled():
            future.exception()

    def _recognize_sync(self, image: PreparedImage) -> InferenceResponse[OcrResult]:
        output = self._engine(image.content)

        if not isinstance(output, RapidOCROutput):
            raise RuntimeError("RapidOCR returned a partial pipeline result")

        result = map_result(output, image)

        return InferenceResponse(
            result=result,
            model=self._config.model_revision,
            usage=Usage(metrics={UsageMetric.INPUT_IMAGES: Decimal(1)}),
            provider_request_id=None,
        )
