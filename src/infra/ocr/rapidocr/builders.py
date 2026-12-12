from math import isfinite

from rapidocr.utils.output import RapidOCROutput

from src.application.imaging.dtos import PreparedImage
from src.application.ocr.dtos import OcrLine, OcrResult, Point


def map_result(output: RapidOCROutput, image: PreparedImage) -> OcrResult:
    boxes, texts, scores = output.boxes, output.txts, output.scores

    if boxes is None and texts is None and scores is None:
        return _build_result(image, ())

    if boxes is None or texts is None or scores is None:
        raise RuntimeError("Incomplete RapidOCR output")

    if not len(boxes) == len(texts) == len(scores):
        raise RuntimeError("Inconsistent RapidOCR output dimensions")

    lines = []

    for box, text, score in zip(boxes, texts, scores, strict=True):
        if not text.strip():
            continue

        confidence = float(score)

        if not isfinite(confidence) or not 0 <= confidence <= 1:
            raise RuntimeError("Invalid OCR confidence")

        polygon = tuple(
            Point(
                x=_normalize_coordinate(float(x), image.width),
                y=_normalize_coordinate(float(y), image.height),
            )
            for x, y in box
        )

        lines.append(OcrLine(text=text, polygon=polygon, confidence=confidence))

    return _build_result(image, tuple(lines))


def _normalize_coordinate(value: float, dimension: int) -> float:
    if not isfinite(value):
        raise RuntimeError("Invalid OCR coordinate")

    return min(1.0, max(0.0, value / dimension))


def _build_result(image: PreparedImage, lines: tuple[OcrLine, ...]) -> OcrResult:
    return OcrResult(text="\n".join(line.text for line in lines), width=image.width, height=image.height, lines=lines)


__all__ = ["map_result"]
