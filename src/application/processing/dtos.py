from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic.alias_generators import to_camel


class CreateProcessingJobDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    operation: str = Field(min_length=1, description="Идентификатор операции обработки")
    params: dict[str, JsonValue] = Field(default_factory=dict, description="Параметры выбранной операции")
    schema_version: int = Field(default=1, ge=1, description="Версия входной спецификации операции")


class ProcessingSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ProcessingResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ProcessingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str
    spec: ProcessingSpec

    execution: JsonValue = Field(default_factory=dict)

    schema_version: int = 1
    processor_version: str = "1"
    result_version: int = 1
