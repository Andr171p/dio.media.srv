from typing import Literal

from dataclasses import dataclass, field

from ddf.application.storage import StoredObjectRef

type ImageMimeType = Literal["image/png", "image/jpeg"]


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """Подготовленное изображение."""

    content: bytes = field(repr=False)

    mime_type: ImageMimeType

    width: int
    height: int


@dataclass(frozen=True, slots=True)
class RawImageSource:
    """Не доверенный пользовательский файл требующий нормализации."""

    ref: StoredObjectRef
    max_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class NormalizedImageSource:
    """Уже нормализованный PNG из pipeline (например, кадр из декодера)."""

    ref: StoredObjectRef
    width: int
    height: int
    max_bytes: int | None = None


type ImageSource = RawImageSource | NormalizedImageSource
