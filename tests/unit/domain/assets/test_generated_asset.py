"""Guarantees publication and lifecycle invariants for generated assets.

Covers provenance via ``logic.create_asset`` (GENERATED ↔ generated_by_job_id),
security-gated publication, immutability after READY, and deletion lifecycle.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.assets.events import AssetDeletionRequested
from src.domain.assets.logic import create_asset
from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetOrigin, AssetStatus
from tests.support.factories.assets import (
    build_asset_scope,
    build_blob_ref,
    build_file_meta,
    build_quarantined_asset,
    build_ready_asset,
)
from tests.support.factories.security import build_security_report

NOW = datetime(2026, 6, 1, tzinfo=UTC)
JOB_ID = uuid4()


def test_generated_without_job_id_is_rejected() -> None:
    with pytest.raises(InvalidStateError, match="generated_by_job_id"):
        create_asset(scope=build_asset_scope(), origin=AssetOrigin.GENERATED, generated_by_job_id=None)


def test_uploaded_with_generated_by_job_id_is_rejected() -> None:
    with pytest.raises(InvalidStateError, match="Uploaded asset cannot have generated_by_job_id"):
        create_asset(scope=build_asset_scope(), origin=AssetOrigin.UPLOADED, generated_by_job_id=JOB_ID)


@pytest.mark.parametrize("verdict", [SecurityVerdict.INFECTED, SecurityVerdict.UNSCANNABLE])
def test_generated_asset_cannot_mark_ready_with_non_clean_report(verdict: SecurityVerdict) -> None:
    asset = build_quarantined_asset(
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=JOB_ID,
    )
    report = build_security_report(blob=asset.blob, verdict=verdict, sha256=None)

    with pytest.raises(InvalidStateError, match="failed security checks"):
        asset.mark_ready(now=NOW, report=report)


def test_generated_asset_rejects_security_report_for_wrong_blob() -> None:
    asset = build_quarantined_asset(
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=JOB_ID,
        blob=build_blob_ref(key="generated/out.json"),
    )
    report = build_security_report(blob=build_blob_ref(key="other.json"), scanned_at=NOW)

    with pytest.raises(InvalidStateError, match="another blob"):
        asset.mark_ready(now=NOW, report=report)


def test_ready_generated_asset_cannot_accept_new_blob() -> None:
    asset = build_ready_asset(
        now=NOW,
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=JOB_ID,
    )

    with pytest.raises(InvalidStateError, match="expected 'pending'"):
        asset.mark_uploaded(meta=build_file_meta(), blob=build_blob_ref(key="rewrite"))


def test_generated_asset_deletion_uses_standard_lifecycle() -> None:
    asset = build_ready_asset(
        now=NOW,
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=JOB_ID,
    )

    list(asset.collect_events())
    changed = asset.request_deletion(now=NOW)

    assert changed is True
    assert asset.status is AssetStatus.DELETING
    events = list(asset.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], AssetDeletionRequested)
