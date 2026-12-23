"""Provider implementations exercised through the public ImageAnalyzer protocol."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import SecretStr

from src.application.images.dtos import PreparedImage
from src.infra.providers.aitunnel import AiTunnelConfig
from src.infra.providers.aitunnel.vision import image_analyzer
from tests.unit.contracts.vision.http_exchange import AnalyzerContract, WireExchange


@pytest.fixture
def vision_payload() -> dict:
    return {
        "kind": "screenshot",
        "description": "Окно приложения «Склад»",
        "observations": ["Открыто окно приложения."],
        "limitations": [],
    }


@pytest.fixture
def wire(vision_payload: dict) -> WireExchange:
    return WireExchange(
        response={
            "id": "vision-completion-1",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(vision_payload, ensure_ascii=False),
                    },
                }
            ],
        }
    )


@pytest.fixture
def prepared_image() -> PreparedImage:
    return PreparedImage(content=b"\x89PNG\r\n\x1a\ncontract-image", mime_type="image/png", width=64, height=32)


@asynccontextmanager
async def _aitunnel(
    wire: WireExchange,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AnalyzerContract]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(wire.reply)) as client:
        monkeypatch.setattr(image_analyzer, "AsyncOpenAI", partial(AsyncOpenAI, http_client=client))
        analyzer = image_analyzer.AiTunnelImageAnalyzer(
            AiTunnelConfig(api_key=SecretStr("contract-test"), base_url="https://vision.test/v1")
        )
        try:
            yield AnalyzerContract(analyzer, "gpt-5.4-mini", {"x-aitunnel-log": "off"})
        finally:
            await analyzer.close()


@pytest.fixture(params=[pytest.param(_aitunnel, id="aitunnel")])
async def implementation(
    request: pytest.FixtureRequest,
    wire: WireExchange,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AnalyzerContract]:
    async with request.param(wire, monkeypatch) as contract:
        yield contract
