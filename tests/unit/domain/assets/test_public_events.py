"""Guarantees public asset events carry namespace and origin for consumer filtering."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.domain.assets.events import AssetReady
from src.domain.assets.types import AssetOrigin
from tests.support.factories.assets import build_quarantined_asset
from tests.support.factories.security import build_security_report

pytestmark = pytest.mark.unit

NOW = datetime(2026, 6, 1, tzinfo=UTC)
JOB_ID = uuid4()


@pytest.mark.parametrize(
    ("origin", "generated_by_job_id"),
    [
        (AssetOrigin.UPLOADED, None),
        (AssetOrigin.GENERATED, JOB_ID),
    ],
)
def test_mark_ready_registers_namespace_and_origin(origin: AssetOrigin, generated_by_job_id) -> None:
    asset = build_quarantined_asset(origin=origin, generated_by_job_id=generated_by_job_id)
    report = build_security_report(blob=asset.blob, scanned_at=NOW, scanned_bytes=asset.meta.size_bytes)

    asset.mark_ready(now=NOW, report=report)
    events = list(asset.collect_events())

    assert len(events) == 1
    ready = events[0]
    assert isinstance(ready, AssetReady)
    assert ready.event_type == "media.asset.ready"
    assert ready.asset_id == asset.id
    assert ready.namespace == asset.scope.namespace
    assert ready.origin == origin.value
    assert "blob" not in ready.__dataclass_fields__
    assert "key" not in ready.__dataclass_fields__
