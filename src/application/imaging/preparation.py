from typing import Protocol

from .dtos import PreparedImage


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

    async def prepare(self, content: bytes, /) -> PreparedImage: ...
