from typing import Annotated, Literal

from dataclasses import dataclass, field

from ddf.application.storage import StoredObjectRef
from pydantic import BaseModel, ConfigDict, Field

type ImageMimeType = Literal["image/png", "image/jpeg"]


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """Подготовленное изображение."""

    content: bytes = field(repr=False)

    mime_type: ImageMimeType

    width: int
    height: int


class RawImageSource(BaseModel):
    """Не доверенный пользовательский файл требующий нормализации."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["raw"] = "raw"
    ref: StoredObjectRef
    max_bytes: int | None = None


class NormalizedImageSource(BaseModel):
    """Уже нормализованный PNG из pipeline (например, кадр из декодера)."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["normalized"] = "normalized"
    ref: StoredObjectRef
    width: int
    height: int
    max_bytes: int | None = None


ImageSource = Annotated[RawImageSource | NormalizedImageSource, Field(discriminator="kind")]
