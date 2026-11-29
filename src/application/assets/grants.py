from pydantic import AnyHttpUrl, AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class DownloadGrant(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True,)

    url: AnyHttpUrl = Field(description="Пред-подписанный URL для скачивания файла")
    expires_at: AwareDatetime = Field(description="Время истечения ссылки")

    headers: dict[str, str] = Field(default_factory=dict)
