from typing import Annotated, Literal

from pydantic import Field, PositiveInt, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict

type OcrModel = Literal["page", "page-column-sort"]

YANDEX_PROVIDER = "yandex_cloud"

YANDEX_OCR_ENDPOINT = "https://ai.api.cloud.yandex.net/ocr/v1/recognizeText"

YANDEX_OCR_MAX_FILE_BYTES = 10_000_000
YANDEX_OCR_MAX_PIXELS = 20_000_000

SUPPORTED_MODELS = frozenset({"page", "page-column-sort"})

PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class YandexOcrConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="YANDEX_OCR_", hide_input_in_errors=True)

    api_key: SecretStr
    folder_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

    endpoint: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = YANDEX_OCR_ENDPOINT

    connect_timeout: PositiveSeconds = 5.0
    socket_connect_timeout: PositiveSeconds = 5.0
    read_timeout: PositiveSeconds = 30.0
    write_timeout: PositiveSeconds = 15.0
    pool_timeout: PositiveSeconds = 5.0

    request_timeout: PositiveSeconds = 60.0

    max_concurrent_requests: PositiveInt = 4

    requests_per_second: PositiveSeconds = 1.0

    max_image_bytes: int = Field(default=YANDEX_OCR_MAX_FILE_BYTES, gt=0, le=YANDEX_OCR_MAX_FILE_BYTES)

    max_image_pixels: int = Field(default=YANDEX_OCR_MAX_PIXELS, gt=0, le=YANDEX_OCR_MAX_PIXELS)

    max_response_bytes: PositiveInt = 16 * 1024 * 1024
