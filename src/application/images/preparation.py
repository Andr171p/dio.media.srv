from typing import Protocol

from ddf.application.storage import ObjectStorage, read_verified_bytes

from .dtos import ImageSource, NormalizedImageSource, PreparedImage, RawImageSource


class ImagePreparer(Protocol):
    """Отвечает за базовый пре-процессинг изображения:

    - проверку фактического формата изображения;
    - ограничение размеров и количества пикселей;
    - исправление EXIF-ориентации;
    - преобразование цветового пространства;
    - обработку прозрачности;
    - нормализацию формата;
    - безопасное декодирование.
    """

    async def prepare(self, content: bytes, /, *, max_side: int | None = None) -> PreparedImage: ...


async def load_prepared_image(
    source: ImageSource,
    *,
    storage: ObjectStorage,
    preparer: ImagePreparer,
    max_side: int | None = None,
) -> PreparedImage:
    """Читает изображение из хранилища и прогоняет через декодер только тогда, когда это реально нужно."""

    content = await read_verified_bytes(source.ref, storage=storage, max_bytes=source.max_bytes)

    match source:
        case RawImageSource():
            if max_side is None:
                return await preparer.prepare(content)
            return await preparer.prepare(content, max_side=max_side)

        case NormalizedImageSource(width=width, height=height):
            if max_side is not None and max(width, height) > max_side:
                return await preparer.prepare(content, max_side=max_side)

            return PreparedImage(content=content, mime_type="image/png", width=width, height=height)

    raise ValueError("Unsupported image source")
