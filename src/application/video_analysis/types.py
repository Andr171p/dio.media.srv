from enum import StrEnum


class VideoAnalysisMode(StrEnum):
    FAST = "fast"
    BALANCED = "balanced"
    ACCURACY = "accuracy"


class VideoContentType(StrEnum):
    """Тип контента анализируемого видео, нужен для выбора алгоритма sampling.
    Вызывающий сервис уже явно знает источник.

    - ``GENERAL`` - изменения сцен, движение, периодические наблюдения;
    - ``SCREEN_SHARE`` - локальные изменения интерфейса, текст, стабильные состояния.
    """

    GENERAL = "general"
    SCREEN_SHARE = "screen_share"


class VideoFailurePolicy(StrEnum):
    """Политика поведения в случае ошибки - определяет допустимость частичного результата.

    - ``STRICT`` - ошибка обязательной подоперации или исчерпание обязательного бюджета
    не позволяет завершить анализ успешно;

    - ``BEST_EFFORT`` - допускается публикация частичного результата с явным указанием пропусков и ошибок.

    При этом ``BEST_EFFORT`` не разрешает игнорировать нарушения scope, повреждение manifest,
    конфликт inference identity или проблемы безопасности.
    """

    STRICT = "strict"
    BEST_EFFORT = "best_effort"
