"""Guarantees topic fan-out publish does not require a bound consumer queue."""

from __future__ import annotations

from typing import Any

import pytest

from src.infra.brokers.rabbit import _allow_unbound_publish

pytestmark = pytest.mark.unit


class _RecordingBroker:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] | None = None

    async def publish(self, *_args: Any, **kwargs: Any) -> None:
        self.kwargs = kwargs


@pytest.mark.asyncio
async def test_fanout_publish_sets_mandatory_false_when_omitted() -> None:
    broker = _allow_unbound_publish(_RecordingBroker())  # type: ignore[arg-type]

    await broker.publish({"ok": True}, routing_key="media.asset.ready.v1")

    assert broker.kwargs is not None
    assert broker.kwargs["mandatory"] is False


@pytest.mark.asyncio
async def test_fanout_publish_keeps_explicit_mandatory() -> None:
    broker = _allow_unbound_publish(_RecordingBroker())  # type: ignore[arg-type]

    await broker.publish({"ok": True}, mandatory=True)

    assert broker.kwargs is not None
    assert broker.kwargs["mandatory"] is True
