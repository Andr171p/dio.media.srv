from pydantic import PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class VideoAnalysisConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDEO_ANALYSIS_")

    max_source_bytes: PositiveInt = 8 * 1024**3

    max_frames_bytes: PositiveInt = 2 * 1024**3
    max_audio_bytes: PositiveInt = 1024**3

    max_manifest_bytes: PositiveInt = 8 * 1024**2
