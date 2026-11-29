from uuid import UUID

from ddf.application.storage import ContentDisposition
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, NonNegativeInt
from pydantic.alias_generators import to_camel

from src.domain.assets.types import AssetStatus


class DownloadDTO(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    disposition: ContentDisposition = ContentDisposition.ATTACHMENT


class FileMetaResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    filename: str = Field(description="Оригинальное имя файла")
    size_bytes: NonNegativeInt = Field(description="Размер файла в байтах")
    content_type: str


class AssetResponse(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    id: UUID = Field(description="Уникальный идентификатор медиа-объекта")
    status: AssetStatus = Field(description="Текущий статус медиа-объекта")

    meta: FileMetaResponse | None = Field(default=None, description="Достоверные характеристики содержимого")

    created_at: AwareDatetime = Field(description="Дата создания")
    ready_at: AwareDatetime | None = Field(default=None, description="Время готовности к использованию")
    deleted_at: AwareDatetime | None = Field(default=None, description="Дата удаления")
