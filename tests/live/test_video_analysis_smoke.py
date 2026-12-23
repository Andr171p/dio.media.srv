"""Live smoke VideoAnalysis: фрагмент реальной записи встречи через HTTP API, workers и настоящих провайдеров.

Gated by ``MEDIA_LIVE=1`` и ``MEDIA_LIVE_VIDEO_PATH`` (запись созвона с демонстрацией экрана), вне default CI.
Из записи вырезается 16 секунд со сменой сцены, анализ ограничен ``time_range`` и 2-3 кадрами - стоимость центы.

Гарантии:
- ``fast``: RapidOCR читает кириллицу с кадров, AI Tunnel Vision описывает их, whisper-1 транскрибирует
  аудиодорожку видео; таймкоды timeline и transcript лежат в запрошенном окне;
- ``accurate``: SpeechKit async проходит submit -> check -> collect для аудио видео, Yandex OCR читает кадры;
- каждый платный вызов сохраняет в ``inference_calls`` реальный usage провайдера.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from os import getenv
from pathlib import Path
from uuid import UUID

import pytest

from tests.e2e.helpers import inference_calls
from tests.e2e.video import FFMPEG_AVAILABLE, cut_mp4_clip
from tests.support.clients.media import MediaClient

pytestmark = [
    pytest.mark.live_provider,
    pytest.mark.slow,
    pytest.mark.skipif(not FFMPEG_AVAILABLE, reason="ffmpeg is required to cut the live clip"),
]

OPERATION = "video_analysis"
# Сетка участников сменяется демонстрацией экрана 1С примерно на 7.5 с фрагмента, речь идёт непрерывно.
CLIP_START_SECONDS = 96
CLIP_DURATION_SECONDS = 16
TIME_RANGE = {"start_ms": 2_000, "end_ms": 14_000}
RANGE_SECONDS = (TIME_RANGE["end_ms"] - TIME_RANGE["start_ms"]) // 1000
CYRILLIC = re.compile(r"[А-Яа-яЁё]{3,}")


@pytest.fixture(scope="module")
def meeting_clip() -> bytes:
    source = Path(getenv("MEDIA_LIVE_VIDEO_PATH", ""))
    if not source.is_file():
        pytest.skip("Set MEDIA_LIVE_VIDEO_PATH to a screen-share meeting recording")
    return cut_mp4_clip(source, start_seconds=CLIP_START_SECONDS, duration_seconds=CLIP_DURATION_SECONDS)


async def _analyze(media_client: MediaClient, clip: bytes, params: dict, *, timeout: float) -> dict:
    asset = await media_client.upload_asset(clip, filename="meeting.mp4", content_type="video/mp4")
    await media_client.wait_for_asset_ready(asset["id"])
    job = await media_client.create_processing_job(asset["id"], operation=OPERATION, params=params)
    return await media_client.wait_for_processing(asset["id"], job["id"], timeout=timeout)


async def _artifact(media_client: MediaClient, completed: dict, kind: str) -> bytes:
    (artifact,) = (item for item in completed["artifacts"] if item["type"] == kind)
    return await media_client.download_asset_bytes(artifact["id"])


def _assert_segments_within_range(transcript: dict) -> None:
    segments = transcript["segments"]
    assert segments, transcript
    for segment in segments:
        assert TIME_RANGE["start_ms"] <= segment["started_ms"] <= segment["ended_ms"] <= TIME_RANGE["end_ms"], segment


def _capability(step: str) -> str:
    return "transcription" if step.startswith("video:audio:") else step.rsplit(":", 1)[-1]


async def _paid_calls(job_id: UUID, *, capabilities: set[str]) -> list[dict]:
    calls = await inference_calls(job_id)
    paid = [call for call in calls if _capability(call["step"]) in capabilities]
    assert {_capability(call["step"]) for call in paid} == capabilities, calls
    assert all(call["status"] == "succeeded" and call["usage"] for call in paid), paid
    return paid


async def test_live_video_analysis_fast_stack(media_client: MediaClient, meeting_clip: bytes) -> None:
    completed = await _analyze(
        media_client,
        meeting_clip,
        {
            "mode": "fast",
            "content_type": "screen_share",
            "time_range": TIME_RANGE,
            "max_visual_frames": 3,
            "transcription": {"profile": "fast", "language": "ru", "word_timestamps": True},
            "ocr": {"mode": "fast", "languages": ["ru"]},
            "vision": {"mode": "fast", "language": "ru"},
        },
        timeout=300.0,
    )

    assert completed["status"] == "succeeded", completed
    result = completed["result"]
    assert result["processed_range"] == TIME_RANGE
    assert result["partial"] is False
    assert result["failed_inferences_count"] == 0
    assert 1 <= result["selected_frames_count"] <= 3
    assert result["ocr_completed_count"] == result["vision_completed_count"] == result["selected_frames_count"]
    timeline = [json.loads(line) for line in (await _artifact(media_client, completed, "timeline")).splitlines()]
    assert all(TIME_RANGE["start_ms"] <= line["timestamp_ms"] < TIME_RANGE["end_ms"] for line in timeline)
    assert any(CYRILLIC.search(line["ocr"]["text"]) for line in timeline), timeline
    assert all(line["vision"]["description"].strip() for line in timeline)
    _assert_segments_within_range(json.loads(await _artifact(media_client, completed, "transcript")))
    paid = await _paid_calls(UUID(str(completed["id"])), capabilities={"vision", "transcription"})
    (audio,) = (call for call in paid if _capability(call["step"]) == "transcription")
    assert Decimal(audio["usage"]["metrics"]["audio_seconds"]) == RANGE_SECONDS


async def test_live_video_analysis_async_speechkit(media_client: MediaClient, meeting_clip: bytes) -> None:
    if not getenv("YANDEX_OCR_API_KEY") or not getenv("YANDEX_OCR_FOLDER_ID"):
        pytest.skip("YANDEX_OCR_API_KEY and YANDEX_OCR_FOLDER_ID required")

    completed = await _analyze(
        media_client,
        meeting_clip,
        {
            "mode": "fast",
            "content_type": "screen_share",
            "time_range": TIME_RANGE,
            "max_visual_frames": 2,
            "transcription": {"profile": "accurate", "language": "ru"},
            "ocr": {"mode": "accuracy", "languages": ["ru"]},
            "vision": None,
        },
        timeout=600.0,
    )

    assert completed["status"] == "succeeded", completed
    result = completed["result"]
    assert result["partial"] is False
    assert result["ocr_completed_count"] == result["selected_frames_count"] >= 1
    assert result["vision_completed_count"] == 0
    timeline = [json.loads(line) for line in (await _artifact(media_client, completed, "timeline")).splitlines()]
    assert any(CYRILLIC.search(line["ocr"]["text"]) for line in timeline), timeline
    _assert_segments_within_range(json.loads(await _artifact(media_client, completed, "transcript")))
    await _paid_calls(UUID(str(completed["id"])), capabilities={"ocr", "transcription"})
