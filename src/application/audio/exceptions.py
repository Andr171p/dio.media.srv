
class AudioPreparationError(Exception):
    pass


class AudioDurationLimitError(AudioPreparationError):
    def __init__(self, duration_ms: int) -> None:
        ...


class InvalidAudioDurationError(AudioPreparationError):
    def __init__(self, duration_ms: int) -> None:
        ...


class AudioChunkLimitError(AudioPreparationError):
    ...


class VadError(Exception):
    pass
