"""Guarantees Asset security verdict and publication immutability rules."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.assets.events import AssetDeleted, AssetReady, AssetRejected
from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetFailureReason, AssetStatus
from tests.support.factories.assets import (
    build_asset,
    build_blob_ref,
    build_file_meta,
    build_quarantined_asset,
    build_ready_asset,
)
from tests.support.factories.security import build_security_report


def test_mark_ready_with_clean_report():
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(blob=asset.blob, scanned_at=now, scanned_bytes=asset.meta.size_bytes)

    asset.mark_ready(now=now, report=report)

    assert asset.status is AssetStatus.READY
    assert asset.ready_at == now
    assert asset.is_ready
    assert asset.security_report is report
    assert asset.failure_reason is None
    events = list(asset.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], AssetReady)
    assert events[0].asset_id == asset.id
    assert events[0].namespace == asset.scope.namespace
    assert events[0].origin == asset.origin.value
    assert events[0].occurred_on == now


@pytest.mark.parametrize("verdict", [SecurityVerdict.INFECTED, SecurityVerdict.UNSCANNABLE])
def test_cannot_publish_non_clean_asset(verdict):
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(blob=asset.blob, verdict=verdict, sha256=None)

    with pytest.raises(InvalidStateError, match="failed security checks"):
        asset.mark_ready(now=now, report=report)


def test_report_blob_mismatch_on_ready():
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_quarantined_asset(now=now, blob=build_blob_ref(key="asset-key"))
    report = build_security_report(blob=build_blob_ref(key="other-key"), scanned_at=now)

    with pytest.raises(InvalidStateError, match="another blob"):
        asset.mark_ready(now=now, report=report)


def test_report_version_mismatch_on_ready():
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_quarantined_asset(now=now, blob=build_blob_ref(version_id="v1"))
    report = build_security_report(blob=build_blob_ref(version_id="v2"), scanned_at=now)

    with pytest.raises(InvalidStateError, match="another blob"):
        asset.mark_ready(now=now, report=report)


def test_reject_infected_asset():
    now = datetime(2026, 3, 2, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(
        blob=asset.blob,
        verdict=SecurityVerdict.INFECTED,
        signature="Eicar-Test-Signature",
        sha256=None,
    )

    asset.reject(now=now, report=report)

    assert asset.status is AssetStatus.REJECTED
    assert asset.failure_reason is AssetFailureReason.MALWARE_DETECTED
    assert asset.security_report is report
    events = list(asset.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], AssetRejected)
    assert events[0].asset_id == asset.id
    assert events[0].namespace == asset.scope.namespace
    assert events[0].origin == asset.origin.value
    assert events[0].occurred_on == now


def test_reject_unscannable_asset():
    now = datetime(2026, 3, 2, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(
        blob=asset.blob,
        verdict=SecurityVerdict.UNSCANNABLE,
        sha256=None,
    )

    asset.reject(now=now, report=report)

    assert asset.status is AssetStatus.REJECTED
    assert asset.failure_reason is AssetFailureReason.CONTENT_NOT_SCANNABLE
    events = list(asset.collect_events())
    assert isinstance(events[0], AssetRejected)


def test_reject_clean_report_forbidden():
    now = datetime(2026, 3, 2, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    report = build_security_report(blob=asset.blob, verdict=SecurityVerdict.CLEAN)

    with pytest.raises(InvalidStateError, match="clean verdict"):
        asset.reject(now=now, report=report)


def test_deleting_asset_cannot_be_published():
    now = datetime(2026, 3, 3, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)
    asset.request_deletion(now=now)
    report = build_security_report(blob=asset.blob, scanned_at=now, scanned_bytes=asset.meta.size_bytes)

    with pytest.raises(InvalidStateError, match="expected 'quarantined'"):
        asset.mark_ready(now=now, report=report)


def test_mark_deleted_idempotency_no_extra_transition():
    now = datetime(2026, 3, 4, tzinfo=UTC)
    asset = build_ready_asset(now=now)
    asset.request_deletion(now=now)
    assert asset.mark_deleted(now=now) is True
    events = list(asset.collect_events())
    deleted_events = [event for event in events if isinstance(event, AssetDeleted)]
    assert len(deleted_events) == 1
    assert deleted_events[0].asset_id == asset.id
    assert deleted_events[0].namespace == asset.scope.namespace
    assert deleted_events[0].origin == asset.origin.value
    assert deleted_events[0].occurred_on == now

    assert asset.mark_deleted(now=now) is False
    assert list(asset.collect_events()) == []
    assert asset.status is AssetStatus.DELETED


def test_deletion_preserves_storage_references():
    now = datetime(2026, 3, 4, tzinfo=UTC)
    blob = build_blob_ref(key="keep-me", version_id="v42")
    meta = build_file_meta()
    asset = build_ready_asset(now=now, blob=blob, meta=meta)
    asset.request_deletion(now=now)
    asset.mark_deleted(now=now)

    assert asset.blob == blob
    assert asset.meta == meta


def test_content_is_immutable_after_acceptance():
    now = datetime(2026, 3, 5, tzinfo=UTC)
    asset = build_quarantined_asset(now=now)

    with pytest.raises(InvalidStateError, match="expected 'pending'"):
        asset.mark_uploaded(meta=build_file_meta(filename="other.jpg"), blob=build_blob_ref(key="other"))


def test_ready_asset_cannot_accept_new_content():
    now = datetime(2026, 3, 5, tzinfo=UTC)
    asset = build_ready_asset(now=now)

    with pytest.raises(InvalidStateError, match="expected 'pending'"):
        asset.mark_uploaded(meta=build_file_meta(), blob=build_blob_ref(key="rewrite"))


def test_reject_report_blob_mismatch():
    now = datetime(2026, 3, 2, tzinfo=UTC)
    asset = build_quarantined_asset(now=now, blob=build_blob_ref(key="asset-key"))
    report = build_security_report(
        blob=build_blob_ref(key="other-key"),
        verdict=SecurityVerdict.INFECTED,
        sha256=None,
    )

    with pytest.raises(InvalidStateError, match="another blob"):
        asset.reject(now=now, report=report)


def test_mark_ready_without_meta_or_blob():
    now = datetime(2026, 3, 1, tzinfo=UTC)
    asset = build_asset(status=AssetStatus.QUARANTINED, meta=None, blob=None)
    report = build_security_report(scanned_at=now)

    with pytest.raises(InvalidStateError, match="Cannot mark asset as ready"):
        asset.mark_ready(now=now, report=report)
