import asyncio
import json
import re
from decimal import Decimal

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.vision.dtos import VisionResult
from src.application.vision.exceptions import UnsupportedVisionConfigurationError, UnsupportedVisionInputError
from src.infra.aitunnel.config import AITUNNEL_PROVIDER, AiTunnelConfig
from src.infra.aitunnel.errors import to_provider_error

from .builders import build_messages, build_response_format, map_usage
from .consts import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
    MAX_OUTPUT_TOKENS,
    MAX_PROMPT_LENGTH,
    MAX_RESPONSE_BYTES,
    MAX_SYSTEM_PROMPT_LENGTH,
    MIN_OUTPUT_TOKENS,
    SUPPORTED_CONTENT_TYPES,
    SUPPORTED_MODELS,
)
from .dtos import ChatCompletionPayload


def _validate_image(image: PreparedImage) -> None:
    if image.mime_type not in SUPPORTED_CONTENT_TYPES:
        raise UnsupportedVisionInputError(f"Unsupported image type: {image.mime_type}")

    if not image.content:
        raise UnsupportedVisionInputError("Image content must not be empty")

    if image.width <= 0 or image.height <= 0:
        raise UnsupportedVisionInputError("Invalid image dimensions")

    if len(image.content) > MAX_IMAGE_BYTES:
        raise UnsupportedVisionInputError(
            "Image exceeds maximum input size"
        )

    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise UnsupportedVisionInputError("Image exceeds maximum pixel count")


def _validate_generation(*, system_prompt: str, prompt: str, max_output_tokens: int) -> None:
    if not system_prompt.strip() or len(system_prompt) > MAX_SYSTEM_PROMPT_LENGTH:
        raise UnsupportedVisionConfigurationError("Invalid system prompt")

    if not prompt.strip() or len(prompt) > MAX_PROMPT_LENGTH:
        raise UnsupportedVisionConfigurationError("Invalid vision prompt")

    if not MIN_OUTPUT_TOKENS <= max_output_tokens <= MAX_OUTPUT_TOKENS:
        raise UnsupportedVisionConfigurationError("Invalid output token budget")


def _build_result(payload: ChatCompletionPayload, *, request_id: str | None) -> VisionResult:
    if len(payload.choices) != 1:
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="unexpected_choices_count",
        )

    choice = payload.choices[0]

    if choice.message.refusal:
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="model_refusal",
        )

    if choice.finish_reason == "length":
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="truncated_response",
        )

    if choice.finish_reason == "content_filter":
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="content_filtered",
        )

    if choice.finish_reason != "stop" or choice.message.tool_calls:
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="unexpected_finish_reason",
        )

    content = choice.message.content

    if content is None or not content.strip():
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="empty_response",
        )

    try:
        return VisionResult.model_validate_json(content)
    except ValueError:
        raise ProviderError(
            AITUNNEL_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="invalid_vision_result",
        ) from None


class AiTunnelImageAnalyzer:
    def __init__(self, config: AiTunnelConfig, *, max_concurrent_requests: int = 4) -> None:
        if max_concurrent_requests < 1:
            raise ValueError("Concurrency must be positive")

        self._client = AsyncOpenAI(
            api_key=config.api_key.get_secret_value(),
            base_url=str(config.base_url),
            timeout=config.timeout,
            max_retries=0,
        )
        self._slots = asyncio.BoundedSemaphore(max_concurrent_requests,)

    # noinspection PyMethodMayBeStatic
    def validate(self, image: PreparedImage, *, model: str, language: str) -> None:
        if model not in SUPPORTED_MODELS:
            raise UnsupportedVisionConfigurationError(f"Unsupported AITunnel vision model: {model}")

        if re.fullmatch(r"[a-z]{2,3}", language) is None:
            raise UnsupportedVisionConfigurationError("Invalid output language")

        _validate_image(image)

    async def analyze(
        self,
        image: PreparedImage,
        *,
        model: str,
        system_prompt: str,
        prompt: str,
        language: str,
        max_output_tokens: int,
    ) -> InferenceResponse[VisionResult]:
        self.validate(image, model=model, language=language)
        _validate_generation(system_prompt=system_prompt, prompt=prompt, max_output_tokens=max_output_tokens)

        async with self._slots:
            messages = build_messages(image, system_prompt=system_prompt, prompt=prompt, language=language)

            try:
                response = await self._client.chat.completions.with_raw_response.create(
                    model=model,
                    messages=messages,
                    response_format=build_response_format(),
                    max_tokens=max_output_tokens,
                    stream=False,
                    n=1,
                    extra_headers={"X-AITunnel-Log": "off"},
                )

            except (APIConnectionError, APIStatusError) as exc:
                raise to_provider_error(exc) from None

            request_id = response.headers.get("x-request-id")

            del messages

            if len(response.content) > MAX_RESPONSE_BYTES:
                raise ProviderError(
                    APIConnectionError,
                    ProviderErrorType.INVALID_RESPONSE,
                    request_id=request_id,
                    code="response_too_large",
                )

            try:
                payload = ChatCompletionPayload.model_validate(json.loads(response.content, parse_float=Decimal))
                request_id = request_id or payload.id
                usage = map_usage(payload.usage, headers=response.headers)

            except (ValueError, ArithmeticError):
                raise ProviderError(
                    AITUNNEL_PROVIDER,
                    ProviderErrorType.INVALID_RESPONSE,
                    request_id=request_id,
                    code="invalid_response_payload",
                ) from None

            result = _build_result(payload, request_id=request_id)

            return InferenceResponse(
                result=result,
                usage=usage,
                model=payload.model,
                provider_request_id=request_id,
            )

    async def close(self) -> None:
        await self._client.close()


__all__ = ["AiTunnelImageAnalyzer"]
