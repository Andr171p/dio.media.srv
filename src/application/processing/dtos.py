from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, PositiveInt
from pydantic.alias_generators import to_camel

from src.domain.processing import ProcessingStatus
from src.domain.processing.types import JsonObject


class CreateProcessingJobDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    operation: str = Field(min_length=1, max_length=64, description="Идентификатор операции обработки")
    params: dict[str, JsonValue] = Field(default_factory=dict, description="Параметры выбранной операции")
    schema_version: int = Field(default=1, ge=1, description="Версия входной спецификации операции")


class ProcessingJobResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    class AssetRefResponse(BaseModel):
        model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

        id: UUID
        type: str

    id: UUID
    asset_id: UUID

    operation: str
    status: ProcessingStatus

    schema_version: PositiveInt
    result_version: PositiveInt

    spec: dict[str, JsonValue]
    result: dict[str, JsonValue] | None = None

    artifacts: tuple[AssetRefResponse, ...] = ()

    failure_code: str | None = None

    created_at: AwareDatetime
    updated_at: AwareDatetime

    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    cancellation_requested_at: AwareDatetime | None = None


class ProcessingSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ProcessingResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ProcessingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: str
    spec: ProcessingSpec

    execution: JsonObject = Field(default_factory=dict)

    schema_version: int = 1
    processor_version: str = "1"
    result_version: int = 1
