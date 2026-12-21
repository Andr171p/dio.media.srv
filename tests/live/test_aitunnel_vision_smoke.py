"""Verify deployed Vision models accept images and structured output via the real provider."""

import os

import pytest

from src.application.images.dtos import PreparedImage
from src.application.inference import UsageMetric
from src.application.vision.config import VisionConfig, VisionProfile
from src.application.vision.prompts import DEFAULT_VISION_PROMPT, VISION_PROMPT_VERSION, resolve_system_prompt
from src.infra.providers.aitunnel import AiTunnelConfig
from src.infra.providers.aitunnel import AiTunnelImageAnalyzer
from src.infra.providers.aitunnel import SUPPORTED_MODELS
from tests.support.vision import build_vision_png

pytestmark = [pytest.mark.live_provider, pytest.mark.slow]


@pytest.fixture
def vision_live_config() -> AiTunnelConfig:
    if os.getenv("MEDIA_LIVE") != "1":
        pytest.skip("Set MEDIA_LIVE=1 to enable real Vision calls")
    if not os.getenv("AITUNNEL_API_KEY") or os.getenv("AITUNNEL_API_KEY") == "e2e-test-key":
        pytest.skip("A real AITUNNEL_API_KEY is required")
    config = AiTunnelConfig(timeout=60)
    if config.base_url.scheme != "https":
        pytest.fail("The live Vision provider requires an HTTPS endpoint")
    return config


@pytest.mark.parametrize("model", sorted(SUPPORTED_MODELS))
async def test_live_vision_model_returns_structured_result(vision_live_config: AiTunnelConfig, model: str) -> None:
    config = VisionConfig()
    profiles: dict[str, VisionProfile] = {
        profile.model.id: profile
        for profile in (
            config.fast,
            config.balanced,
            config.accuracy,
        )
        if profile.model.provider == "aitunnel"
    }
    tokens = profiles[model].max_output_tokens if model in profiles else 768
    image = PreparedImage(content=build_vision_png(), mime_type="image/png", width=96, height=64)
    analyzer = AiTunnelImageAnalyzer(vision_live_config)
    try:
        response = await analyzer.analyze(
            image,
            model=model,
            system_prompt=resolve_system_prompt(VISION_PROMPT_VERSION),
            prompt=DEFAULT_VISION_PROMPT.strip(),
            language="en",
            max_output_tokens=tokens,
        )
    finally:
        await analyzer.close()

    assert response.result.description
    assert response.usage is not None
    assert response.usage.metrics[UsageMetric.INPUT_IMAGES] == 1
