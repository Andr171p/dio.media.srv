from unittest.mock import AsyncMock, MagicMock

import pytest
from ddf.api.logging.middleware import REQUEST_ID_HEADER
from httpx import ASGITransport, AsyncClient

from src.api import app
from src.api.health import health_state


@pytest.mark.asyncio
async def test_health_endpoints_follow_lifespan_and_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AITUNNEL_API_KEY", "unit-test-key")
    monkeypatch.setenv("SPEECHKIT_API_KEY", "unit-test-key")
    monkeypatch.setenv("TRANSCRIPTION_FAST_MODEL__PROVIDER", "aitunnel")
    monkeypatch.setenv("TRANSCRIPTION_FAST_MODEL__ID", "fast")
    monkeypatch.setenv("TRANSCRIPTION_ACCURATE_MODEL__PROVIDER", "yandex_cloud")
    monkeypatch.setenv("TRANSCRIPTION_ACCURATE_MODEL__ID", "accurate")
    monkeypatch.setattr(health_state, "started", False)
    monkeypatch.setattr(health_state, "draining", False)

    engine = MagicMock()
    connection = AsyncMock()
    engine.connect.return_value.__aenter__.return_value = connection
    engine.dispose = AsyncMock()
    monkeypatch.setattr("src.api.dependencies.db.engine", engine)

    storage = MagicMock()
    client = AsyncMock()
    storage.get_client.return_value.__aenter__.return_value = client
    storage.close = AsyncMock()
    monkeypatch.setattr("src.api.dependencies.storage.s3_client", storage)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as api:
        response = await api.get("/health/live")
        assert response.status_code == 200
        assert response.json() == {"status": "up"}
        assert response.headers[REQUEST_ID_HEADER]
        assert (await api.get("/health/startup")).status_code == 503
        assert (await api.get("/health/ready")).status_code == 503
        connection.execute.assert_not_awaited()
        client.head_bucket.assert_not_awaited()

        async with app.router.lifespan_context(app):
            assert (await api.get("/health/startup")).status_code == 200
            assert (await api.get("/health/ready")).status_code == 200
            connection.execute.assert_awaited_once()
            client.head_bucket.assert_awaited_once()

            client.head_bucket.side_effect = TimeoutError
            response = await api.get("/health/ready")
            assert response.status_code == 503
            assert response.json() == {"status": "down"}
            assert (await api.get("/health/live")).status_code == 200

        assert (await api.get("/health/ready")).status_code == 503
        engine.dispose.assert_awaited_once()
        storage.close.assert_awaited_once()
