"""Public Vision flows use the HTTP simulator and enforce artifact isolation."""

import hashlib
from http import HTTPStatus
from uuid import UUID, uuid4

import httpx
import pytest

from src.application.vision.dtos import VisionResult
from tests.e2e.harness.stack import ManagedStack
from tests.e2e.helpers import inference_calls
from tests.support.clients.eventually import eventually
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.aitunnel import VISION_RESULT
from tests.support.provider_simulator.scenarios import ProviderScenario
from tests.support.vision import build_vision_png

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.fixture
def vision_simulator(e2e_stack: ManagedStack | None, simulator_admin: SimulatorAdmin) -> SimulatorAdmin:
    if e2e_stack is None:
        pytest.skip("Vision E2E requires the managed simulator stack")
    return simulator_admin


@pytest.fixture
async def image_asset(vision_simulator: SimulatorAdmin, media_client: MediaClient) -> UUID:
    asset = await media_client.upload_asset(
        build_vision_png(2800, 1400), filename="vision.png", content_type="image/png"
    )
    await media_client.wait_for_asset_ready(asset["id"])
    return asset["id"]


async def test_vision_publishes_artifact_and_reuses_equivalent_request(
    media_client: MediaClient,
    vision_simulator: SimulatorAdmin,
    image_asset: UUID,
) -> None:
    params = {"mode": "balanced", "language": "ru"}
    job = await media_client.create_processing_job(image_asset, operation="vision", params=params)
    completed = await media_client.wait_for_processing(image_asset, job["id"])

    assert completed["status"] == "succeeded", completed
    (artifact,) = completed["artifacts"]
    assert artifact["type"] == "vision"
    payload = await media_client.download_asset_bytes(artifact["id"])
    assert VisionResult.model_validate_json(payload) == VisionResult.model_validate(VISION_RESULT)
    assert completed["result"] == {"kind": VISION_RESULT["kind"], "description": VISION_RESULT["description"]}

    reused = await media_client.create_processing_job(image_asset, operation="vision", params=params)
    assert reused["id"] == job["id"]
    assert await vision_simulator.submission_count() == 1


async def test_custom_prompt_and_mode_change_execution(
    media_client: MediaClient,
    vision_simulator: SimulatorAdmin,
    image_asset: UUID,
) -> None:
    prompt = "Опиши только верхнюю панель «DIOS»."
    expected: dict[str, dict] = {}
    jobs = set()

    for mode in ("fast", "accuracy"):
        job = await media_client.create_processing_job(
            image_asset,
            operation="vision",
            params={"mode": mode, "prompt": prompt},
        )
        finished = await media_client.wait_for_processing(image_asset, job["id"])
        assert finished["status"] == "succeeded", finished
        jobs.add(job["id"])
        expected[mode] = (await vision_simulator.counters())["last_vision_request"]
        assert expected[mode]["prompt_sha256"] == hashlib.sha256(prompt.encode()).hexdigest()

    assert len(jobs) == 2
    assert expected["fast"]["width"] < expected["accuracy"]["width"] <= 2800
    assert expected["fast"]["max_tokens"] < expected["accuracy"]["max_tokens"]
    assert await vision_simulator.submission_count() == 2


async def test_invalid_model_output_fails_without_artifact_or_paid_retry(
    media_client: MediaClient,
    vision_simulator: SimulatorAdmin,
    image_asset: UUID,
) -> None:
    await vision_simulator.set_scenario(ProviderScenario.INVALID_RESPONSE)

    job = await media_client.create_processing_job(image_asset, operation="vision", params={"mode": "fast"})
    failed = await media_client.wait_for_processing(image_asset, job["id"])

    assert failed["status"] == "failed"
    assert failed["failureCode"]
    assert not failed["artifacts"]
    assert await vision_simulator.submission_count() == 1
    (call,) = await inference_calls(UUID(str(job["id"])))
    assert (call["status"], call["failure_code"]) == ("failed", "abandoned")
    assert call["finished_at"] is not None


async def test_cancel_during_inference_prevents_publication(
    media_client: MediaClient,
    vision_simulator: SimulatorAdmin,
    image_asset: UUID,
) -> None:
    await vision_simulator.set_scenario(ProviderScenario.PAUSED)
    try:
        job = await media_client.create_processing_job(image_asset, operation="vision", params={"mode": "fast"})
        await eventually(
            vision_simulator.counters,
            lambda counters: counters["active_requests"] == 1 and counters["last_vision_request"] is not None,
        )
        await media_client.delete_asset(image_asset, expect_status=HTTPStatus.CONFLICT)
        cancellation = await media_client.cancel_processing_job(image_asset, job["id"])
        assert cancellation["status"] in {"cancelling", "cancelled"}
    finally:
        await vision_simulator.set_scenario()
    cancelled = await media_client.wait_for_processing(image_asset, job["id"])

    assert cancelled["status"] == "cancelled"
    assert not cancelled["artifacts"]
    assert await vision_simulator.submission_count() == 1
    calls = await inference_calls(UUID(str(job["id"])))
    assert all(call["status"] in {"succeeded", "failed"} and call["finished_at"] for call in calls), calls


@pytest.mark.security
async def test_vision_result_and_artifact_are_private_to_asset_scope(
    media_client: MediaClient,
    image_asset: UUID,
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
) -> None:
    job = await media_client.create_processing_job(image_asset, operation="vision", params={"mode": "fast"})
    finished = await media_client.wait_for_processing(image_asset, job["id"])
    assert finished["status"] == "succeeded"
    (artifact,) = finished["artifacts"]
    foreign_headers = {**e2e_headers, "X-E2E-Organization-Id": str(uuid4()), "X-E2E-User-Id": str(uuid4())}

    result = await e2e_client.get(
        f"/api/user/v1/assets/{image_asset}/processing-jobs/{job['id']}",
        headers=foreign_headers,
    )
    download = await e2e_client.post(
        f"/api/user/v1/assets/{artifact['id']}/download",
        headers=foreign_headers,
        json={},
    )

    assert result.status_code in {HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN}
    assert download.status_code in {HTTPStatus.NOT_FOUND, HTTPStatus.FORBIDDEN}
