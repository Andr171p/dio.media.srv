from src.application.images.dtos import PreparedImage
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.ocr.dtos import OcrLine, OcrResult, Point
from src.infra.providers.yandex_cloud.ocr.config import YANDEX_PROVIDER
from src.infra.providers.yandex_cloud.ocr.dtos import TextAnnotation, Vertex


def _normalize_coordinate(value: int, dimension: int) -> float:
    return min(1.0, max(0.0, value / dimension))


def _build_point(vertex: Vertex, *, width: int, height: int) -> Point:
    return Point(x=_normalize_coordinate(vertex.x, width), y=_normalize_coordinate(vertex.y, height))


def _validate_geometry(annotation: TextAnnotation, image: PreparedImage, *, request_id: str | None) -> None:
    if (annotation.width, annotation.height) != (image.width, image.height):
        raise ProviderError(
            YANDEX_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="image_dimensions_mismatch",
        )

    has_lines = any(block.lines for block in annotation.blocks)

    if has_lines and annotation.rotate not in {"ANGLE_0", "ANGLE_UNSPECIFIED"}:
        raise ProviderError(
            YANDEX_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            request_id=request_id,
            code="unsupported_coordinate_rotation",
        )


def map_result(annotation: TextAnnotation, image: PreparedImage, *, request_id: str | None) -> OcrResult:
    _validate_geometry(annotation, image, request_id=request_id)

    lines = tuple(
        OcrLine(
            text=line.text,
            polygon=tuple(
                _build_point(vertex, width=annotation.width, height=annotation.height)
                for vertex in line.bounding_box.vertices
            ),
            confidence=None,
        )
        for block in annotation.blocks
        for line in block.lines
        if line.text.strip()
    )

    text = annotation.full_text

    if not text.strip() and lines:
        text = "\n".join(line.text for line in lines)

    return OcrResult(text=text, width=image.width, height=image.height, lines=lines)


__all__ = ["map_result"]
