from pydantic import PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class ImagePreparationConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IMAGE_PREPARATION_")

    max_input_bytes: PositiveInt = 20 * 1024 * 1024

    max_pixels: PositiveInt = 25_000_000

    max_width: PositiveInt = 10_000
    max_height: PositiveInt = 10_000

    max_output_bytes: PositiveInt = 50 * 1024 * 1024

    max_concurrent_preparations: PositiveInt = 2
