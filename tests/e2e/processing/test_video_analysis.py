"""P0: VideoAnalysis end-to-end на синтетическом MP4 против HTTP-симулятора провайдеров.

Гарантии:
- выбранные кадры один раз уходят в OCR и Vision, аудио - в транскрибацию; публикуются timeline и transcript;
- падение ``STRICT`` закрывает все незавершённые inference calls задачи;
- не-видео asset отклоняется ``400 unsupported_video_input`` до создания задачи;
- видео без звука в ``BEST_EFFORT`` даёт частичный результат без transcript, в ``STRICT`` - FAILED без артефактов;
- ``time_range`` ограничивает анализ окном, повторный запрос переиспользует результат без платных вызовов;
- временный 429 провайдера переживается ретраем, workspace ``processing/{job_id}/`` очищается.

Провал означает, что видео-воркер не собран/не запускается, оркестрация теряет кадры или платит дважды,
либо после задачи в object storage остаются промежуточные кадры и аудио.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from uuid import UUID

import httpx
import pytest

from tests.e2e.harness.stack import ManagedStack
from tests.e2e.helpers import inference_calls, workspace_object_count
from tests.e2e.video import FFMPEG_AVAILABLE, build_synthetic_mp4
from tests.support.clients.eventually import eventually
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import ProviderScenario
from tests.support.vision import build_vision_png

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.slow,
    pytest.mark.skipif(not FFMPEG_AVAILABLE, reason="ffmpeg is required to build synthetic video"),
]

OPERATION = "video_analysis"
TRANSCRIPTION = {"profile": "fast", "language": "ru"}
VISION = {"mode": "fast", "language": "ru"}
OCR = {"mode": "fast", "languages": ["ru"]}
# Сцена короче минимального интервала отбора режима ``fast`` сливается с соседней.
FAST_MIN_SELECTION_SECONDS = 4


@pytest.fixture
def video_simulator(e2e_stack: ManagedStack | None, simulator_admin: SimulatorAdmin) -> SimulatorAdmin:
    if e2e_stack is None:
        pytest.skip("Video analysis E2E requires the managed simulator stack")
    return simulator_admin


async def _upload_video(media_client: MediaClient, content: bytes, *, filename: str) -> UUID:
    asset = await media_client.upload_asset(content, filename=filename, content_type="video/mp4")
    await media_client.wait_for_asset_ready(asset["id"])
    return asset["id"]


async def _timeline(media_client: MediaClient, completed: dict) -> list[dict]:
    (timeline,) = (artifact for artifact in completed["artifacts"] if artifact["type"] == "timeline")
    payload = await media_client.download_asset_bytes(timeline["id"])
    return [json.loads(line) for line in payload.decode().splitlines() if line]


async def test_multimodal_analysis_publishes_timeline_and_transcript(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    scenes = ("red", "green", "blue")
    content = build_synthetic_mp4(scenes=scenes, scene_seconds=FAST_MIN_SELECTION_SECONDS)
    asset_id = await _upload_video(media_client, content, filename="scenes.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"mode": "fast", "transcription": TRANSCRIPTION, "ocr": OCR, "vision": VISION},
    )
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] == "succeeded", completed
    assert sorted(artifact["type"] for artifact in completed["artifacts"]) == ["timeline", "transcript"]
    result = completed["result"]
    selected = result["selected_frames_count"]
    assert selected == len(scenes)
    assert result["ocr_completed_count"] == result["vision_completed_count"] == selected
    assert result["failed_inferences_count"] == 0
    assert result["partial"] is False
    timeline = await _timeline(media_client, completed)
    assert [line["frame_index"] for line in timeline] == list(range(selected))
    assert all(line["ocr"] is not None and line["vision"] is not None for line in timeline)
    assert await video_simulator.submission_count() == 2 * selected + 1


async def test_silent_screen_share_publishes_partial_result_when_best_effort(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(audio=False), filename="silent.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={
            "content_type": "screen_share",
            "failure_policy": "best_effort",
            "transcription": TRANSCRIPTION,
            "vision": VISION,
        },
    )
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] == "succeeded", completed
    assert [artifact["type"] for artifact in completed["artifacts"]] == ["timeline"]
    result = completed["result"]
    assert result["partial"] is True
    assert result["transcript_asset_id"] is None
    assert result["vision_completed_count"] == result["selected_frames_count"] >= 1
    assert await video_simulator.submission_count() == result["selected_frames_count"]


async def test_silent_video_fails_without_artifacts_when_strict(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(audio=False), filename="silent-strict.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"failure_policy": "strict", "transcription": TRANSCRIPTION, "vision": VISION},
    )
    failed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert failed["status"] == "failed", failed
    assert failed["failureCode"]
    assert not failed["artifacts"]
    assert await video_simulator.submission_count() == 0


async def test_strict_failure_closes_every_unfinished_inference_call(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(audio=False), filename="invalid.mp4")
    await video_simulator.set_scenario(ProviderScenario.INVALID_RESPONSE)

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"failure_policy": "strict", "ocr": OCR, "vision": VISION},
    )
    failed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert failed["status"] == "failed", failed
    calls = await inference_calls(UUID(str(job["id"])))
    assert calls
    assert all(call["status"] == "failed" and call["finished_at"] for call in calls), calls
    assert any(call["failure_code"] == "abandoned" for call in calls), calls


async def test_non_video_asset_is_rejected_before_job_creation(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    asset = await media_client.upload_asset(build_vision_png(640, 360), filename="image.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    response = await e2e_client.post(
        f"/api/user/v1/assets/{asset['id']}/processing-jobs",
        headers=e2e_headers,
        json={"operation": OPERATION, "schemaVersion": 1, "params": {"vision": VISION}},
    )

    assert response.status_code == HTTPStatus.BAD_REQUEST, response.text
    assert response.json()["errorCode"] == "unsupported_video_input"
    assert await video_simulator.submission_count() == 0


async def test_time_range_limits_analysis_and_equivalent_request_reuses_result(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    content = build_synthetic_mp4(scenes=("red", "green", "blue", "yellow", "white", "black"))
    asset_id = await _upload_video(media_client, content, filename="long.mp4")
    params = {"time_range": {"start_ms": 4_000, "end_ms": 8_000}, "vision": VISION}

    job = await media_client.create_processing_job(asset_id, operation=OPERATION, params=params)
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)
    submissions = await video_simulator.submission_count()
    reused = await media_client.create_processing_job(asset_id, operation=OPERATION, params=params)

    assert completed["status"] == "succeeded", completed
    assert completed["result"]["processed_range"] == {"start_ms": 4_000, "end_ms": 8_000}
    timeline = await _timeline(media_client, completed)
    assert timeline
    assert all(4_000 <= line["timestamp_ms"] < 8_000 for line in timeline)
    assert reused["id"] == job["id"]
    assert await video_simulator.submission_count() == submissions


async def test_transient_rate_limit_is_retried_and_workspace_is_purged(
    media_client: MediaClient,
    video_simulator: SimulatorAdmin,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(), filename="rate-limited.mp4")
    await video_simulator.set_scenario(ProviderScenario.RATE_LIMITED)

    job = await media_client.create_processing_job(asset_id, operation=OPERATION, params={"vision": VISION})
    await eventually(video_simulator.submission_count, lambda count: count >= 1, timeout=90.0)
    await video_simulator.set_scenario(ProviderScenario.SUCCESS)
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] == "succeeded", completed
    result = completed["result"]
    assert result["vision_completed_count"] == result["selected_frames_count"]
    assert result["partial"] is False
    assert await video_simulator.submission_count() > result["selected_frames_count"]
    await eventually(lambda: workspace_object_count(UUID(str(job["id"]))), lambda count: count == 0, timeout=60.0)
