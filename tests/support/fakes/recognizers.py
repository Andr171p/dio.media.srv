from decimal import Decimal
from pathlib import Path

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse, Usage, UsageMetric
from src.application.inference.provider_errors import ProviderError
from src.application.ocr.dtos import OcrResult
from src.application.transcription.dtos import Transcript, TranscriptionSpec


class FakeOcrRecognizer:
    """Предсказуемый OCR recognizer на границе application protocol."""

    def __init__(
        self,
        *,
        text: str = "DIOS 12345",
        result: OcrResult | None = None,
        error: ProviderError | None = None,
        validation_error: Exception | None = None,
    ) -> None:
        self.text = text
        self.result = result
        self.error = error
        self.validation_error = validation_error
        self.invocation_count = 0
        self.validate_calls = 0
        self.last_model: str | None = None
        self.last_languages: tuple[str, ...] | None = None

    def validate(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...],
    ) -> None:
        del image
        self.validate_calls += 1
        self.last_model = model
        self.last_languages = languages
        if self.validation_error is not None:
            raise self.validation_error

    async def recognize(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...],
    ) -> InferenceResponse[OcrResult]:
        self.validate(image, model=model, languages=languages)
        self.invocation_count += 1
        self.last_model = model
        self.last_languages = languages

        if self.error is not None:
            raise self.error

        result = self.result or OcrResult(
            text=self.text,
            width=image.width,
            height=image.height,
            lines=(),
        )
        return InferenceResponse(
            result=result,
            model=model,
            usage=Usage(metrics={UsageMetric.INPUT_IMAGES: Decimal(1)}),
            provider_request_id="fake-ocr-1",
        )


class FakeSpeechRecognizer:
    """Predictable direct speech recognizer with request counting."""

    def __init__(self, response: InferenceResponse[Transcript] | None = None) -> None:
        self.response = response
        self.requests_count = 0
        self.validate_calls = 0
        self.validation_error: Exception | None = None

    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        del spec, model
        self.validate_calls += 1
        if self.validation_error is not None:
            raise self.validation_error

    async def recognize(
        self,
        audio: Path,
        spec: TranscriptionSpec,
        *,
        model: str,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]:
        del audio, spec, model, duration_ms
        self.requests_count += 1
        if self.response is None:
            raise RuntimeError("FakeSpeechRecognizer has no response configured")
        return self.response


class FakeAsyncSpeechRecognizer:
    """Predictable async speech recognizer with submit/poll/collect tracking."""

    def __init__(
        self,
        *,
        operation_id: str = "op-1",
        response: InferenceResponse[Transcript] | None = None,
        ready_after_polls: int = 1,
    ) -> None:
        self.operation_id = operation_id
        self.response = response
        self.ready_after_polls = ready_after_polls
        self.submit_count = 0
        self.poll_count = 0
        self.collect_count = 0
        self.validate_calls = 0
        self.validation_error: Exception | None = None

    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        del spec, model
        self.validate_calls += 1
        if self.validation_error is not None:
            raise self.validation_error

    async def submit(self, audio: Path, spec: TranscriptionSpec, *, model: str) -> str:
        del audio, spec, model
        self.submit_count += 1
        return self.operation_id

    async def is_ready(self, request_id: str) -> bool:
        del request_id
        self.poll_count += 1
        return self.poll_count >= self.ready_after_polls

    async def get_result(
        self,
        request_id: str,
        spec: TranscriptionSpec,
        *,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]:
        del request_id, spec, duration_ms
        self.collect_count += 1
        if self.response is None:
            raise RuntimeError("FakeAsyncSpeechRecognizer has no response configured")
        return self.response
