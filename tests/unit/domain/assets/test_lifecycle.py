"""Guarantees Asset upload, publication, and deletion lifecycle invariants."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.assets.events import AssetDeleted, AssetDeletionRequested
from src.domain.assets.types import AssetStatus
from tests.support.factories.assets import (
    build_asset,
    build_blob_ref,
    build_file_meta,
    build_quarantined_asset,
    build_ready_asset,
)
from tests.support.factories.security import build_security_report


def test_mark_uploaded_pending_to_quarantined():
    meta = build_file_meta()
    blob = build_blob_ref()
    asset = build_asset(status=AssetStatus.PENDING)

    asset.mark_uploaded(meta=meta, blob=blob)

    assert asset.status is AssetStatus.QUARANTINED
    assert asset.meta is meta
    assert asset.blob is blob


@pytest.mark.parametrize(
    "status",
    [
        AssetStatus.QUARANTINED,
        AssetStatus.READY,
        AssetStatus.REJECTED,
        AssetStatus.FAILED,
        AssetStatus.DELETING,
        AssetStatus.DELETED,
    ],
)
def test_mark_uploaded_rejects_invalid_status(status):
    asset = build_asset(status=status, meta=build_file_meta(), blob=build_blob_ref())

    with pytest.raises(InvalidStateError):
        asset.mark_uploaded(meta=build_file_meta(), blob=build_blob_ref())


def test_mark_ready_quarantined_to_ready():
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(blob=asset.blob, scanned_at=now, scanned_bytes=asset.meta.size_bytes)

    asset.mark_ready(now=now, report=report)

    assert asset.status is AssetStatus.READY
    assert asset.ready_at == now
    assert asset.is_ready
    assert asset.security_report is report


@pytest.mark.parametrize(
    ("meta", "blob"),
    [
        (None, build_blob_ref()),
        (build_file_meta(), None),
        (None, None),
    ],
)
def test_mark_ready_requires_meta_and_blob(meta, blob):
    asset = build_asset(status=AssetStatus.QUARANTINED, meta=meta, blob=blob)
    now = datetime.now(UTC)
    report = build_security_report(blob=blob or build_blob_ref(), scanned_at=now)

    with pytest.raises(InvalidStateError, match="Cannot mark asset as ready"):
        asset.mark_ready(now=now, report=report)


@pytest.mark.parametrize(
    "status",
    [
        AssetStatus.PENDING,
        AssetStatus.QUARANTINED,
        AssetStatus.READY,
        AssetStatus.REJECTED,
        AssetStatus.FAILED,
    ],
)
def test_request_deletion_allowed_states(status):
    now = datetime(2026, 4, 1, tzinfo=UTC)
    asset = build_asset(status=status, meta=build_file_meta(), blob=build_blob_ref())

    changed = asset.request_deletion(now=now)

    assert changed is True
    assert asset.status is AssetStatus.DELETING
    assert asset.deletion_requested_at == now
    events = list(asset.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], AssetDeletionRequested)
    assert events[0].asset_id == asset.id
    assert events[0].occurred_on == now


@pytest.mark.parametrize("status", [AssetStatus.DELETING, AssetStatus.DELETED])
def test_request_deletion_idempotent(status):
    now = datetime(2026, 4, 1, tzinfo=UTC)
    asset = build_asset(status=status)

    changed = asset.request_deletion(now=now)

    assert changed is False
    assert list(asset.collect_events()) == []


def test_mark_deleted_from_deleting():
    now = datetime(2026, 5, 1, tzinfo=UTC)
    asset = build_asset(status=AssetStatus.DELETING)
    asset.deletion_requested_at = now

    changed = asset.mark_deleted(now=now)

    assert changed is True
    assert asset.status is AssetStatus.DELETED
    assert asset.deleted_at == now
    events = list(asset.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], AssetDeleted)
    assert events[0].asset_id == asset.id
    assert events[0].namespace == asset.scope.namespace
    assert events[0].origin == asset.origin.value
    assert events[0].occurred_on == now


def test_mark_deleted_idempotent_when_already_deleted():
    now = datetime(2026, 5, 1, tzinfo=UTC)
    asset = build_asset(status=AssetStatus.DELETED)
    asset.deleted_at = now

    changed = asset.mark_deleted(now=now)

    assert changed is False
    assert list(asset.collect_events()) == []


def test_deleted_asset_cannot_be_marked_ready():
    now = datetime(2026, 5, 1, tzinfo=UTC)
    asset = build_ready_asset(now=now)
    asset.request_deletion(now=now)
    asset.mark_deleted(now=now)
    report = build_security_report(blob=asset.blob, scanned_at=now, scanned_bytes=asset.meta.size_bytes)

    with pytest.raises(InvalidStateError):
        asset.mark_ready(now=now, report=report)


def test_deletion_preserves_blob_reference():
    now = datetime(2026, 5, 1, tzinfo=UTC)
    blob = build_blob_ref(key="keep-me")
    asset = build_ready_asset(blob=blob)
    asset.request_deletion(now=now)
    asset.mark_deleted(now=now)

    assert asset.blob == blob
