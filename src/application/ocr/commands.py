from src.application.imaging.preparation import ImagePreparer
from src.application.inference import InferenceResponse

from .dtos import OcrResult, OcrSpec
from .recognizer import OcrRecognizer


async def recognize_image(
    content: bytes,
    spec: OcrSpec,
    *,
    preparer: ImagePreparer,
    recognizer: OcrRecognizer,
) -> InferenceResponse[OcrResult]:
    image = await preparer.prepare(content)
    return await recognizer.recognize(image, languages=spec.languages)


__all__ = ["recognize_image"]
