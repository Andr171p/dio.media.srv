from enum import StrEnum


class TranscriptionProfile(StrEnum):
    FAST = "fast"
    ACCURATE = "accurate"


class RecognitionMode(StrEnum):
    DIRECT = "direct"
    ASYNC = "async"
