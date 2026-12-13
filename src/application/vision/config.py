from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.application.inference import ModelRef

from .types import VisionMode


class VisionProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: ModelRef
    max_output_tokens: int = Field(ge=128, le=4096,)
    max_image_side: int = Field(ge=512, le=4096)


class VisionConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VISION_", env_nested_delimiter="__")

    fast: VisionProfile = Field(
        default_factory=lambda: VisionProfile(
            model=ModelRef(provider="aitunnel", id="gemini-3.5-flash-lite"),
            max_output_tokens=384,
            max_image_side=1280,
        )
    )

    balanced: VisionProfile = Field(
        default_factory=lambda: VisionProfile(
            model=ModelRef(provider="yandex_cloud", id="qwen3.6-35b-a3b"),
            max_output_tokens=768,
            max_image_side=1920,
        )
    )

    accuracy: VisionProfile = Field(
        default_factory=lambda: VisionProfile(
            model=ModelRef(provider="aitunnel", id="gpt-5.4-mini"),
            max_output_tokens=1536,
            max_image_side=2560,
        )
    )

    def resolve(self, mode: VisionMode) -> VisionProfile:
        match mode:
            case VisionMode.FAST:
                return self.fast

            case VisionMode.BALANCED:
                return self.balanced

            case VisionMode.ACCURACY:
                return self.accuracy

        raise ValueError(f"Unsupported vision mode: {mode}")
