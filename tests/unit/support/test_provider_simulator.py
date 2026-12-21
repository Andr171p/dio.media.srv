"""Guarantees provider simulator HTTP contract basics used by e2e/load."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from tests.support.provider_simulator.app import app
from tests.support.provider_simulator.state import STATE


@pytest.fixture
def client() -> TestClient:
    STATE.reset()
    return TestClient(app)


@pytest.mark.unit
def test_aitunnel_transcription_success(client: TestClient) -> None:
    # Minimal RIFF header + silence-ish payload
    wav = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
    wav += (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (16000).to_bytes(4, "little")
    wav += (32000).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
    wav += b"data" + (3200).to_bytes(4, "little") + b"\x00" * 3200

    response = client.post(
        "/v1/audio/transcriptions",
        headers={"Authorization": "Bearer e2e-test-key"},
        files={"file": ("a.wav", io.BytesIO(wav), "audio/wav")},
        data={"model": "fast", "response_format": "verbose_json", "language": "ru"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["text"]
    assert body["segments"]
    assert client.get("/__admin/counters", params={"api_key": "e2e-test-key"}).json()["submission_count"] == 1


@pytest.mark.unit
def test_speechkit_async_lifecycle(client: TestClient) -> None:
    from base64 import b64encode

    content = b64encode(b"RIFF....WAVE").decode()
    client.post(
        "/__admin/scenario",
        json={"api_key": "e2e-test-key", "scenario": "success", "latency": "instant"},
    )
    submit = client.post(
        "/stt/v3/recognizeFileAsync",
        headers={"Authorization": "Api-Key e2e-test-key"},
        json={"content": content, "recognitionModel": {"model": "general"}},
    )
    assert submit.status_code == 200
    op_id = submit.json()["id"]

    poll = client.get(f"/operations/{op_id}", headers={"Authorization": "Api-Key e2e-test-key"})
    assert poll.status_code == 200
    assert poll.json()["done"] is True

    rec = client.get(
        "/stt/v3/getRecognition",
        params={"operation_id": op_id},
        headers={"Authorization": "Api-Key e2e-test-key"},
    )
    assert rec.status_code == 200
    assert "привет" in rec.text.encode().decode("unicode_escape") or "\\u043f" in rec.text

    import json

    from src.infra.providers.yandex_cloud.speechkit.asynchronous.dtos import RecognitionEvent

    line = rec.text.strip().splitlines()[0]
    payload = json.loads(line)
    event = RecognitionEvent.model_validate(payload.get("result", payload))
    assert event.final is not None
    assert event.audio_cursors is not None
    assert event.audio_cursors.final_index == 0
    assert event.final.alternatives[0].languages[0].probability == 1.0
