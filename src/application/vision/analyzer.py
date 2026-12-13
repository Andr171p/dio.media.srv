from typing import Protocol

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse

from .dtos import VisionResult


class ImageAnalyzer(Protocol):
    def validate(self, image: PreparedImage, *, model: str, language: str) -> None: ...

    async def analyze(
        self,
        image: PreparedImage,
        *,
        model: str,
        system_prompt: str,
        prompt: str,
        language: str,
        max_output_tokens: int,
    ) -> InferenceResponse[VisionResult]: ...
