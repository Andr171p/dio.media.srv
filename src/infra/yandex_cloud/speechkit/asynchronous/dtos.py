from typing import Any

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt
from pydantic.alias_generators import to_camel


class SpeechKitDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class OperationError(SpeechKitDTO):
    code: int
    message: str = ""


class Operation(SpeechKitDTO):
    id: str = Field(min_length=1)
    done: bool = False
    error: OperationError | None = None


class AudioCursors(SpeechKitDTO):
    received_data_ms: int | None = None
    final_index: int | None = None


class Word(SpeechKitDTO):
    text: str
    start_time_ms: NonNegativeInt
    end_time_ms: NonNegativeInt


class LanguageEstimation(SpeechKitDTO):
    language_code: str
    probability: float = Field(ge=0, le=1)


class Alternative(SpeechKitDTO):
    text: str

    start_time_ms: NonNegativeInt | None = None
    end_time_ms: NonNegativeInt | None = None

    words: tuple[Word, ...] = ()
    languages: tuple[LanguageEstimation, ...] = ()


class AlternativeUpdate(SpeechKitDTO):
    alternatives: tuple[Alternative, ...] = ()
    channel_tag: str | None = None


class FinalRefinement(SpeechKitDTO):
    final_index: int
    normalized_text: AlternativeUpdate | None = None


class RecognitionEvent(SpeechKitDTO):
    audio_cursors: AudioCursors | None = None

    final: AlternativeUpdate | None = None
    final_refinement: FinalRefinement | None = None

    channel_tag: str | None = None

    status_code: dict[str, Any] | None = None
