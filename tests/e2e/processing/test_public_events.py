"""E2E: integrating services can follow asset/job lifecycle from RabbitMQ; HTTP poll remains fallback."""

from __future__ import annotations

from typing import Any

import os
from collections.abc import Callable
from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont

from tests.support.clients.eventually import eventually
from tests.support.clients.media import MediaClient
from tests.support.clients.simulator import SimulatorAdmin
from tests.support.provider_simulator.scenarios import ProviderScenario
from tests.support.rabbit import bound_media_queue, read_envelope

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _png_bytes() -> bytes:
    image = Image.new("RGB", (240, 80), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((20, 25), "EVT", fill=(0, 0, 0), font=ImageFont.load_default())
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _amqp_url() -> str:
    host = os.getenv("RABBIT_HOST", "localhost")
    port = os.getenv("RABBIT_PORT", "5672")
    username = os.getenv("RABBIT_USERNAME", "media")
    password = os.getenv("RABBIT_PASSWORD", "media")
    return f"amqp://{username}:{password}@{host}:{port}/"


class _EventCollector:
    def __init__(self, queue: Any) -> None:
        self._queue = queue
        self.seen: list[dict[str, Any]] = []

    async def collect_until(
        self,
        *,
        event_type: str,
        predicate: Callable[[dict[str, Any]], bool],
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        async def _read() -> list[dict[str, Any]]:
            try:
                envelope = await read_envelope(self._queue, timeout=1.0)
            except TimeoutError:
                return list(self.seen)
            self.seen.append(envelope)
            return list(self.seen)

        matched = await eventually(
            _read,
            lambda items: any(item.get("event_type") == event_type and predicate(item) for item in items),
            timeout=timeout,
            interval=0.2,
        )
        return next(item for item in matched if item.get("event_type") == event_type and predicate(item))


@pytest.mark.asyncio
async def test_ocr_lifecycle_is_observable_from_rabbit_and_http(
    media_client: MediaClient,
    simulator_admin: SimulatorAdmin,
) -> None:
    await simulator_admin.set_scenario(ProviderScenario.SUCCESS)
    exchange = os.getenv("RABBIT_EXCHANGE", "dios.events")

    async with bound_media_queue(_amqp_url(), exchange_name=exchange) as queue:
        events = _EventCollector(queue)
        asset = await media_client.upload_asset(_png_bytes(), filename="event.png", content_type="image/png")
        ready_http = await media_client.wait_for_asset_ready(asset["id"])
        ready_event = await events.collect_until(
            event_type="media.asset.ready",
            predicate=lambda item: item["payload"]["asset_id"] == str(asset["id"]),
        )

        job = await media_client.create_processing_job(
            asset["id"],
            operation="ocr",
            params={"mode": "fast", "languages": ["en"]},
        )
        completed = await media_client.wait_for_processing(asset["id"], job["id"])
        started = await events.collect_until(
            event_type="media.processing.job.started",
            predicate=lambda item: item["payload"]["job_id"] == str(job["id"]),
        )
        succeeded = await events.collect_until(
            event_type="media.processing.job.succeeded",
            predicate=lambda item: item["payload"]["job_id"] == str(job["id"]),
        )
        generated_ready = await events.collect_until(
            event_type="media.asset.ready",
            predicate=lambda item: item["payload"].get("origin") == "generated",
        )

    assert ready_http["status"] == "ready"
    assert ready_event["payload"]["origin"] == "uploaded"
    assert ready_event["payload"]["namespace"]
    assert completed["status"] == "succeeded"
    assert started["payload"]["asset_id"] == str(asset["id"])
    assert started["payload"]["operation"] == "ocr"
    assert succeeded["payload"]["operation"] == "ocr"
    assert generated_ready["payload"]["namespace"] == ready_event["payload"]["namespace"]
    polled = await media_client.get_processing_job(asset["id"], job["id"])
    assert polled["status"] == "succeeded"
