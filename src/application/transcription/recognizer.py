from typing import Protocol

from enum import StrEnum
from pathlib import Path

from src.application.inference import InferenceResponse

from .dtos import Transcript, TranscriptionSpec


class RecognitionMode(StrEnum):
    DIRECT = "direct"
    ASYNC = "async"


class SpeechRecognizer(Protocol):
    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        """Проверяет поддержку запрошенных возможностей."""

    async def recognize(
        self,
        audio: Path,
        spec: TranscriptionSpec,
        *,
        model: str,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]: ...


class AsyncSpeechRecognizer(Protocol):
    def validate(self, spec: TranscriptionSpec, *, model: str) -> None: ...

    async def submit(self, audio: Path, spec: TranscriptionSpec, *, model: str) -> str:
        """Создаёт внешнюю операцию и возвращает её ID."""

    async def is_ready(self, request_id: str) -> bool:
        """Проверяет состояние, выбрасывает ошибку при failure."""

    async def get_result(
        self,
        request_id: str,
        spec: TranscriptionSpec,
        *,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]: ...


type AnySpeechRecognizer = SpeechRecognizer | AsyncSpeechRecognizer


__all__ = ["AnySpeechRecognizer", "AsyncSpeechRecognizer", "RecognitionMode", "SpeechRecognizer"]
