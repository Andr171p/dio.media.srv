from datetime import timedelta

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict

MiB = 1024**2
GiB = 1024**3


class UploadConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="UPLOAD_")

    max_size_bytes: PositiveInt = Field(
        default=10 * GiB,
        description="Максимальных размер загружаемого файла",
    )

    multipart_threshold_bytes: PositiveInt = Field(
        default=32 * MiB,
        description="Порог размера файла в байтах, начиная с которого используется multipart загрузка",
    )
    multipart_part_size_bytes: PositiveInt = Field(
        default=16 * MiB,
        ge=5 * MiB,
        description="Размер одного чанка в байтах при multipart загрузке (для S3 минимум 5 MiB)",
    )

    session_ttl: timedelta = Field(
        default=timedelta(hours=1),
        description="Время жизни сессии загрузки, в течение которого загрузка должна быть завершена",
    )
    grant_ttl: timedelta = Field(
        default=timedelta(minutes=10),
        description="Время жизни пред-подписанного URL",
    )


class ExpirationConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EXPIRATION_")

    batch_size: PositiveInt = Field(default=100, le=1000)
    max_batches: PositiveInt = Field(default=20)
    schedule_interval: timedelta = Field(
        default=timedelta(minutes=1),
        description="Периодичность запуска очистки истёкших сессий",
    )
