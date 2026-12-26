"""P0: Frame extraction end-to-end на синтетическом MP4 без платного inference.

Гарантии:
- по ``timestamps_ms`` публикуются generated assets ``frame:{requested_ms}`` с JPEG и парой requested/actual;
- несортированные эквивалентные timestamps переиспользуют ту же задачу;
- не-видео asset отклоняется ``400 unsupported_video_input`` до создания задачи;
- timestamp за пределами duration завершает задачу FAILED без опубликованных артефактов;
- отмена не оставляет задачу в ``succeeded``;
- workspace ``processing/{job_id}/`` очищается после успеха.

Провал означает, что video worker не извлекает кадры, fingerprint не канонизирует timestamps,
не-видео проходит в pipeline, либо после задачи в object storage остаются промежуточные кадры.
"""

from __future__ import annotations

from http import HTTPStatus
from uuid import UUID

import httpx
import pytest

from tests.e2e.helpers import workspace_object_count
from tests.e2e.video import FFMPEG_AVAILABLE, build_synthetic_mp4
from tests.support.clients.eventually import eventually
from tests.support.clients.media import MediaClient
from tests.support.vision import build_vision_png

pytestmark = [
    pytest.mark.e2e,
    pytest.mark.slow,
    pytest.mark.skipif(not FFMPEG_AVAILABLE, reason="ffmpeg is required to build synthetic video"),
]

OPERATION = "frame_extraction"
JPEG_MAGIC = b"\xff\xd8\xff"
REQUESTED_TIMESTAMPS_MS = (0, 1000)


async def _upload_video(media_client: MediaClient, content: bytes, *, filename: str) -> UUID:
    asset = await media_client.upload_asset(content, filename=filename, content_type="video/mp4")
    await media_client.wait_for_asset_ready(asset["id"])
    return asset["id"]


async def test_frame_extraction_publishes_jpeg_frames_for_requested_timestamps(
    media_client: MediaClient,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(), filename="frames.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": list(REQUESTED_TIMESTAMPS_MS), "format": "jpeg"},
    )
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] == "succeeded", completed
    result = completed["result"]
    duration_ms = result["duration_ms"]
    frames = result["frames"]
    assert duration_ms > 0
    assert len(frames) == len(REQUESTED_TIMESTAMPS_MS)
    assert {frame["requested_ms"] for frame in frames} == set(REQUESTED_TIMESTAMPS_MS)
    artifact_types = {artifact["type"] for artifact in completed["artifacts"]}
    assert artifact_types == {f"frame:{timestamp}" for timestamp in REQUESTED_TIMESTAMPS_MS}

    for frame in frames:
        requested_ms = frame["requested_ms"]
        actual_ms = frame["actual_ms"]
        assert actual_ms >= 0
        assert actual_ms <= requested_ms
        assert actual_ms <= duration_ms
        artifact = frame["artifact"]
        assert artifact["type"] == f"frame:{requested_ms}"
        payload = await media_client.download_asset_bytes(UUID(str(artifact["id"])))
        assert payload
        assert payload.startswith(JPEG_MAGIC)


async def test_unsorted_equivalent_timestamps_reuse_same_job(
    media_client: MediaClient,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(), filename="reuse-frames.mp4")

    first = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": [1000, 0], "format": "jpeg"},
    )
    completed = await media_client.wait_for_processing(asset_id, first["id"], timeout=180.0)
    reused = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": [0, 1000], "format": "jpeg"},
    )

    assert completed["status"] == "succeeded", completed
    assert reused["id"] == first["id"]


async def test_non_video_asset_is_rejected_before_job_creation(
    media_client: MediaClient,
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    asset = await media_client.upload_asset(build_vision_png(640, 360), filename="image.png", content_type="image/png")
    await media_client.wait_for_asset_ready(asset["id"])

    response = await e2e_client.post(
        f"/api/user/v1/assets/{asset['id']}/processing-jobs",
        headers=e2e_headers,
        json={
            "operation": OPERATION,
            "schemaVersion": 1,
            "params": {"timestamps_ms": [0], "format": "jpeg"},
        },
    )

    assert response.status_code == HTTPStatus.BAD_REQUEST, response.text
    assert response.json()["errorCode"] == "unsupported_video_input"


async def test_timestamp_beyond_duration_fails_without_artifacts(
    media_client: MediaClient,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(), filename="beyond-duration.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": [0, 60_000], "format": "jpeg"},
    )
    failed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert failed["status"] == "failed", failed
    assert failed["failureCode"]
    assert not failed["artifacts"]
    assert failed.get("result") is None


async def test_cancel_frame_extraction_does_not_succeed(
    media_client: MediaClient,
) -> None:
    content = build_synthetic_mp4(scenes=("red", "green", "blue", "yellow", "white", "black"), scene_seconds=2)
    asset_id = await _upload_video(media_client, content, filename="cancel-frames.mp4")
    timestamps_ms = list(range(0, 12_000, 400))

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": timestamps_ms, "format": "jpeg"},
    )
    await media_client.cancel_processing_job(asset_id, job["id"])
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] != "succeeded", completed
    if completed["status"] == "cancelled":
        assert not completed.get("artifacts")


async def test_workspace_is_purged_after_successful_extraction(
    media_client: MediaClient,
) -> None:
    asset_id = await _upload_video(media_client, build_synthetic_mp4(), filename="purge-frames.mp4")

    job = await media_client.create_processing_job(
        asset_id,
        operation=OPERATION,
        params={"timestamps_ms": list(REQUESTED_TIMESTAMPS_MS), "format": "jpeg"},
    )
    completed = await media_client.wait_for_processing(asset_id, job["id"], timeout=180.0)

    assert completed["status"] == "succeeded", completed
    await eventually(
        lambda: workspace_object_count(UUID(str(job["id"]))),
        lambda count: count == 0,
        timeout=60.0,
    )
