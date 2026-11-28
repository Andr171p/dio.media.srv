from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt
from pydantic.alias_generators import to_camel

from src.domain.uploads.types import UploadMode, UploadStatus

from .grants import UploadGrant


class CreateUploadDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    filename: str = Field(min_length=1, max_length=255, description="Оригинальное имя файла")
    size_bytes: NonNegativeInt = Field(description="Размер файла в байтах")
    content_type: str | None = None


class UploadedPart(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    part_number: int = Field(ge=1, le=10_000)
    etag: str = Field(min_length=1)


class UploadedPartResponse(UploadedPart):
    size_bytes: NonNegativeInt


class CompleteUploadDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    parts: tuple[UploadedPart, ...] = Field(default_factory=tuple, max_length=10_000)


class SignUploadPartsDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    part_numbers: tuple[PositiveInt, ...] = Field(min_length=1, max_length=100)


class UploadResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    id: UUID = Field(description="Уникальный идентификатор загрузки")
    asset_id: UUID = Field(description="Идентификатор медиа-объекта")
    mode: UploadMode = Field(description="Выбранный режим загрузки")
    status: UploadStatus = Field(description="Текущий статус загрузки")

    created_at: AwareDatetime = Field(description="Дата создания сессии")
    expires_at: AwareDatetime = Field(description="Дата истечения сессии")
    completed_at: AwareDatetime | None = Field(default=None, description="Дата завершения сессии")


class UploadAccess(BaseModel):
    """Отдельное представление для получения состояния вместе с разрешением."""

    upload: UploadResponse
    grant: UploadGrant | None = None
