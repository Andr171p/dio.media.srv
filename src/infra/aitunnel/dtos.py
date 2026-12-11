from decimal import Decimal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, NonNegativeInt

from src.application.inference import Quantity


class Word(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(validation_alias=AliasChoices("word", "text"))

    start: Decimal = Field(ge=0, allow_inf_nan=False)
    end: Decimal = Field(ge=0, allow_inf_nan=False)

    speaker: str | int | None = None
    speaker_label: str | int | None = None

    confidence: float | None = Field(default=None, ge=0, le=1)

    @property
    def speaker_id(self) -> str | None:
        sid = self.speaker_label if self.speaker_label is not None else self.speaker
        return str(sid) if sid is not None else None


class Segment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str

    start: Decimal = Field(ge=0, allow_inf_nan=False)
    end: Decimal = Field(ge=0, allow_inf_nan=False)

    speaker: str | int | None = None

    words: tuple[Word, ...] = ()


class TranscriptionUsage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    seconds: Quantity | None = None

    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    total_tokens: NonNegativeInt | None = None

    cost_rub: Quantity | None = None


class TranscriptionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str

    language: str | None = None
    duration: Decimal | None = None
    model: str | None = None

    segments: tuple[Segment, ...] = ()
    words: tuple[Word, ...] = ()

    usage: TranscriptionUsage | None = None
