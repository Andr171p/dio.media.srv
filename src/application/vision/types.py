from enum import StrEnum


class VisionMode(StrEnum):
    """Режим работы vision processing operation:

    - ``FAST`` - Краткие описания, индексация, массовая обработка кадров.
    - ``BALANCED`` - Скриншоты, вложения, интерфейсы, стандартные пользовательские задачи.
    - ``ACCURACY`` - Сложные схемы, документы, детальный анализ изображений.
    """

    FAST = "fast"
    BALANCED = "balanced"
    ACCURACY = "accuracy"


class ImageKind(StrEnum):
    SCREENSHOT = "screenshot"
    DIAGRAM = "diagram"
    PHOTO = "photo"
    DOCUMENT = "document"
    CHART = "chart"
    ILLUSTRATION = "illustration"
    OTHER = "other"
