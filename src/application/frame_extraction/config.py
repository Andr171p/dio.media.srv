from pydantic import PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class FrameExtractionConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FRAME_EXTRACTION_")

    max_source_bytes: PositiveInt = 8 * 1024**3
    max_frames_bytes: PositiveInt = 256 * 1024**2
    max_manifest_bytes: PositiveInt = 1 * 1024**2
