from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter
from pydantic.alias_generators import to_camel

type Rotation = Literal["ANGLE_UNSPECIFIED", "ANGLE_0", "ANGLE_90", "ANGLE_180", "ANGLE_270"]


class _YandexModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )


class Vertex(_YandexModel):
    x: int = 0
    y: int = 0


class Polygon(_YandexModel):
    vertices: tuple[Vertex, ...] = Field(min_length=3)


class Line(_YandexModel):
    text: str
    bounding_box: Polygon


class Block(_YandexModel):
    lines: tuple[Line, ...] = ()


class TextAnnotation(_YandexModel):
    width: PositiveInt
    height: PositiveInt

    blocks: tuple[Block, ...] = ()

    full_text: str = ""

    rotate: Rotation = "ANGLE_UNSPECIFIED"


class RecognizeTextResponse(_YandexModel):
    text_annotation: TextAnnotation


class RecognizeTextEnvelope(_YandexModel):
    result: RecognizeTextResponse


type OcrResponse = RecognizeTextEnvelope | RecognizeTextResponse

response_adapter: TypeAdapter[OcrResponse] = TypeAdapter(OcrResponse)  # type: ignore[arg-type]
