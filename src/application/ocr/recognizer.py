from typing import Protocol

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse

from .dtos import OcrResult


class OcrRecognizer(Protocol):
    async def recognize(
        self,
        image: PreparedImage,
        *,
        model: str,
        languages: tuple[str, ...]
    ) -> InferenceResponse[OcrResult]: ...
