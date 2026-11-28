from typing import Annotated, Literal

from pydantic import AnyHttpUrl, AwareDatetime, BaseModel, ConfigDict, Field, PositiveInt
from pydantic.alias_generators import to_camel


class _BaseUploadGrant(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class PutUploadGrant(_BaseUploadGrant):
    type: Literal["put"] = "put"

    url: AnyHttpUrl = Field(description="Пред-подписанный URL для отправки файла через HTTP PUT")
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="Требуемые HTTP-заголовки которые нужно включить в PUT запрос",
    )
    expires_at: AwareDatetime = Field(description="Время истечения ссылки")


class PostUploadGrant(_BaseUploadGrant):
    type: Literal["post"] = "post"

    url: AnyHttpUrl
    fields: dict[str, str]
    expires_at: AwareDatetime


class MultipartUploadGrant(_BaseUploadGrant):
    type: Literal["multipart"] = "multipart"

    part_size_bytes: int
    part_count: int
    expires_at: AwareDatetime


class UploadPartGrant(_BaseUploadGrant):
    part_number: PositiveInt
    url: AnyHttpUrl
    headers: dict[str, str] = Field(
        default_factory=dict,
    )
    expires_at: AwareDatetime


UploadGrant = Annotated[
    PutUploadGrant | PostUploadGrant | MultipartUploadGrant,
    Field(discriminator="type"),
]
