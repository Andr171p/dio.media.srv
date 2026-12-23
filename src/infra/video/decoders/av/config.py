from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class PyAvConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PYAV_")

    decoder_threads: int = Field(default=2, ge=1, le=32)
    reformat_threads: int = Field(default=1, ge=1, le=8)

    max_source_bytes: int = Field(default=8 * 1024**3, gt=0)
    max_frame_pixels: int = Field(default=16_000_000, gt=0)
    max_frame_side: int = Field(default=8192, gt=0)
    max_thumbnail_side: int = Field(default=1024, ge=128, le=2048)
    max_decoded_frames: int = Field(default=1_000_000, gt=0)
    max_image_bytes: int = Field(default=64 * 1024**2, gt=0)

    png_compression: int = Field(default=1, ge=0, le=9)

    seek_enabled: bool = True
