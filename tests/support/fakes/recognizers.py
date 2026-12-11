from pathlib import Path

from src.application.inference import InferenceResponse
from src.application.transcription.dtos import Transcript, TranscriptionSpec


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
