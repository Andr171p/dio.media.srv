from typing import Literal

from dataclasses import dataclass, field

type ImageMimeType = Literal["image/png", "image/jpeg"]


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """Подготовленное изображение."""

    content: bytes = field(repr=False)

    mime_type: ImageMimeType

    width: int
    height: int
