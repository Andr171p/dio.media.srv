from typing import Any

import wave
from decimal import Decimal
from pathlib import Path

from src.application.inference import InferenceResponse
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.inference.usage import Usage, UsageMetric
from src.application.transcription import Transcript, TranscriptionSpec
from src.application.transcription.exceptions import UnsupportedTranscriptionConfigurationError
from src.infra.providers.yandex_cloud.speechkit.config import SpeechKitConfig
from src.infra.providers.yandex_cloud.speechkit.consts import MODELS, YANDEX_CLOUD_PROVIDER

from .builders import build_transcript
from .client import SpeechKitClient
from .encoding import encode_wav
from .languages import resolve_language


class SpeechKitAsyncSpeechRecognizer:
    def __init__(self, config: SpeechKitConfig) -> None:
        self._config = config
        self._client = SpeechKitClient(config)

    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        if model not in MODELS:
            raise UnsupportedTranscriptionConfigurationError(f"Unsupported SpeechKit model: {model}")

        resolve_language(spec.language)

    async def submit(self, audio: Path, spec: TranscriptionSpec, *, model: str) -> str:
        self.validate(spec, model=model)

        try:
            content = await encode_wav(audio, max_file_bytes=self._config.max_file_bytes)
        except (OSError, EOFError, ValueError, wave.Error):
            raise ProviderError(YANDEX_CLOUD_PROVIDER, ProviderErrorType.REJECTED, code="invalid_audio") from None

        payload: dict[str, Any] = {
            "content": content,
            "recognitionModel": {
                "model": model,
                "audioFormat": {
                    "containerAudio": {
                        "containerAudioType": "WAV",
                    },
                },
                "languageRestriction": {
                    "restrictionType": "WHITELIST",
                    "languageCode": [resolve_language(spec.language)],
                },
                "textNormalization": {
                    "textNormalization": "TEXT_NORMALIZATION_ENABLED",
                    "profanityFilter": False,
                    "literatureText": False,
                },
                "audioProcessingType": "FULL_DATA",
            },
        }

        if spec.diarization:
            payload["speakerLabeling"] = {"speakerLabeling": "SPEAKER_LABELING_ENABLED"}

        operation = await self._client.submit(payload)
        return operation.id

    async def is_ready(self, request_id: str) -> bool:
        operation = await self._client.get_operation(request_id)

        if operation.id != request_id:
            raise ProviderError(
                YANDEX_CLOUD_PROVIDER,
                ProviderErrorType.INVALID_RESPONSE,
                request_id=request_id,
                code="operation_id_mismatch",
            )

        if operation.done and operation.error is not None:
            raise ProviderError(
                YANDEX_CLOUD_PROVIDER,
                ProviderErrorType.OPERATION_FAILED,
                request_id=request_id,
                code=str(operation.error.code),
            )

        return operation.done

    async def get_result(
        self,
        request_id: str,
        spec: TranscriptionSpec,
        *,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]:
        events = await self._client.get_recognition(request_id)
        transcript = build_transcript(events, spec, duration_ms=duration_ms, operation_id=request_id)
        return InferenceResponse(
            result=transcript,
            provider_request_id=request_id,
            usage=Usage(metrics={UsageMetric.AUDIO_SECONDS: (Decimal(duration_ms) / 1000)}),
        )

    async def close(self) -> None:
        await self._client.close()
