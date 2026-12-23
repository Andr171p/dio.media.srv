"""Гарантии Yandex OCR HTTP-адаптера против локального симулятора.

Платный cloud в CI не вызывается: endpoint указывает на Provider Simulator.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr
from uvicorn import Config

from src.application.images.dtos import PreparedImage
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.infra.providers.yandex_cloud.ocr.config import YandexOcrConfig
from src.infra.providers.yandex_cloud.ocr.sync import YandexOcrRecognizer
from tests.support.provider_simulator.app import app
from tests.support.provider_simulator.scenarios import ProviderScenario
from tests.support.provider_simulator.state import STATE


@pytest.fixture
async def simulator_base_url() -> AsyncIterator[str]:
    import socket

    from uvicorn import Server

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = Config(app=app, host="127.0.0.1", port=port, log_level="warning")
    server = Server(config)
    task = __import__("asyncio").create_task(server.serve())

    try:
        for _ in range(50):
            if server.started:
                break
            await __import__("asyncio").sleep(0.05)
        yield f"http://127.0.0.1:{port}/ocr/v1/recognizeText"
    finally:
        server.should_exit = True
        await task


def _image() -> PreparedImage:
    return PreparedImage(content=b"\x89PNG" + b"0" * 64, mime_type="image/png", width=100, height=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_http_200_returns_valid_inference_response(simulator_base_url: str) -> None:
    STATE.reset("e2e-test-key")
    STATE.configure("e2e-test-key", scenario=ProviderScenario.SUCCESS)

    recognizer = YandexOcrRecognizer(
        YandexOcrConfig(
            api_key=SecretStr("e2e-test-key"),
            folder_id="folder",
            endpoint=simulator_base_url,
        )
    )

    response = await recognizer.recognize(_image(), model="page", languages=("ru", "en"))

    assert response.result.text == "DIOS 12345"
    assert response.model == "page"
    assert response.usage is not None
    assert response.provider_request_id == "sim-page"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_uses_model_from_recognize_not_stale_config(simulator_base_url: str) -> None:
    STATE.reset("e2e-test-key")
    recognizer = YandexOcrRecognizer(
        YandexOcrConfig(
            api_key=SecretStr("e2e-test-key"),
            folder_id="folder",
            endpoint=simulator_base_url,
        )
    )

    response = await recognizer.recognize(_image(), model="page-column-sort", languages=("en",))

    assert response.provider_request_id == "sim-page-column-sort"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        (ProviderScenario.RATE_LIMITED, ProviderErrorType.UNAVAILABLE),
        (ProviderScenario.UNAVAILABLE, ProviderErrorType.UNKNOWN),
        (ProviderScenario.INVALID_RESPONSE, ProviderErrorType.INVALID_RESPONSE),
    ],
)
async def test_provider_error_mapping(
    simulator_base_url: str,
    scenario: ProviderScenario,
    expected: ProviderErrorType,
) -> None:
    STATE.reset("e2e-test-key")
    STATE.configure("e2e-test-key", scenario=scenario)

    recognizer = YandexOcrRecognizer(
        YandexOcrConfig(
            api_key=SecretStr("e2e-test-key"),
            folder_id="folder",
            endpoint=simulator_base_url,
        )
    )

    with pytest.raises(ProviderError) as exc_info:
        await recognizer.recognize(_image(), model="page", languages=("ru",))

    assert exc_info.value.error_type is expected
