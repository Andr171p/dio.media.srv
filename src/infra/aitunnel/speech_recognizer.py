from typing import Literal

import json
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path

from openai import APIConnectionError, APIStatusError, AsyncOpenAI, omit
from pydantic import ValidationError

from src.application.inference import InferenceResponse, ReportedCharge, Usage, UsageMetric
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.transcription import Transcript, TranscriptionSpec
from src.application.transcription.exceptions import UnsupportedTranscriptionConfigurationError

from .builders import build_transcript
from .config import AiTunnelConfig
from .consts import PROVIDER, SEGMENT_DIARIZATION_MODELS, WORD_DIARIZATION_MODELS, WORD_TIMESTAMP_MODELS
from .dtos import TranscriptionPayload, TranscriptionUsage

type ResponseFormat = Literal["json", "verbose_json", "diarized_json"]


def _resolve_response_format(spec: TranscriptionSpec, model: str) -> ResponseFormat:
    if spec.diarization:
        if model in SEGMENT_DIARIZATION_MODELS:
            return "diarized_json"

        return "verbose_json"

    if spec.word_timestamps:
        return "verbose_json"

    return "json"


def _to_provider_error(error: APIConnectionError | APIStatusError) -> ProviderError:
    if isinstance(error, APIStatusError):
        return ProviderError(
            PROVIDER,
            (
                ProviderErrorType.REJECTED
                if error.status_code
                in {
                    HTTPStatus.BAD_REQUEST,
                    HTTPStatus.UNAUTHORIZED,
                    HTTPStatus.PAYMENT_REQUIRED,
                    HTTPStatus.FORBIDDEN,
                    HTTPStatus.CONTENT_TOO_LARGE,
                    HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    HTTPStatus.UNPROCESSABLE_ENTITY,
                }
                else ProviderErrorType.UNKNOWN
            ),
            status_code=error.status_code,
            request_id=error.response.headers.get("x-request-id"),
        )

    return ProviderError(PROVIDER, ProviderErrorType.UNKNOWN)


def _map_usage(usage: TranscriptionUsage | None) -> Usage | None:
    if usage is None:
        return None

    values = {
        UsageMetric.AUDIO_SECONDS: usage.seconds,
        UsageMetric.INPUT_TOKENS: usage.input_tokens,
        UsageMetric.OUTPUT_TOKENS: usage.output_tokens,
        UsageMetric.TOTAL_TOKENS: usage.total_tokens,
    }

    metrics = {metric.value: Decimal(value) for metric, value in values.items() if value is not None}

    reported_charge = ReportedCharge(amount=usage.cost_rub, currency="RUB") if usage.cost_rub is not None else None

    if not metrics and reported_charge is None:
        return None

    return Usage(metrics=metrics, reported_charge=reported_charge)


class AiTunnelSpeechRecognizer:
    def __init__(self, config: AiTunnelConfig) -> None:
        self._config = config
        self._client = AsyncOpenAI(
            api_key=self._config.api_key.get_secret_value(),
                base_url=str(self._config.base_url),
            timeout=self._config.timeout,
        )

    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        if not model.strip():
            raise UnsupportedTranscriptionConfigurationError("Model must not be empty")

        if spec.word_timestamps and model not in WORD_TIMESTAMP_MODELS:
            raise UnsupportedTranscriptionConfigurationError(f"{model} does not support word timestamps")

        if spec.diarization and model not in WORD_DIARIZATION_MODELS | SEGMENT_DIARIZATION_MODELS:
            raise UnsupportedTranscriptionConfigurationError(f"{model} does not support diarization")

    async def recognize(
        self,
        audio: Path,
        spec: TranscriptionSpec,
        *,
        model: str,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]:
        self.validate(spec, model=model)

        if duration_ms <= 0:
            raise ValueError("Invalid audio duration")

        response_format = _resolve_response_format(spec, model)

        granularities: list[Literal["word", "segment"]] = []

        if spec.word_timestamps:
            granularities.append("word")

        word_diarization = spec.diarization and model in WORD_DIARIZATION_MODELS

        try:
            with audio.open("rb") as file:
                response = await self._client.audio.transcriptions.with_raw_response.create(
                    model=model,
                    file=file,
                    language=spec.language or omit,
                    response_format=response_format,
                    timestamp_granularities=granularities or omit,
                    chunking_strategy="auto" if response_format == "diarized_json" else omit,
                    extra_body={"diarize": "true"} if word_diarization else None,
                )
        except (APIConnectionError, APIStatusError) as exc:
            raise _to_provider_error(exc) from None

        request_id = response.headers.get("x-request-id")

        try:
            payload = TranscriptionPayload.model_validate(json.loads(response.content, parse_float=Decimal))
            usage = _map_usage(payload.usage)
            transcript = build_transcript(payload, spec, duration_ms)

        except (ValueError, ValidationError):
            raise ProviderError(PROVIDER, ProviderErrorType.INVALID_RESPONSE, request_id=request_id) from None

        return InferenceResponse(
            result=transcript,
            usage=usage,
            model=payload.model,
            provider_request_id=request_id,
        )

    async def close(self) -> None:
        await self._client.close()


__all__ = ["AiTunnelSpeechRecognizer"]
