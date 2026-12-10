"""Guarantees security policy gates before scan and publish."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.application.security.exceptions import (
    SecurityFileSizeExceededError,
    SecurityPolicyChangedError,
    SecurityReportExpiredError,
    SecurityReportInvalidError,
    StaleSignatureDatabaseError,
)
from src.application.security.policies import (
    ensure_publishable,
    ensure_scannable,
    ensure_signature_database_fresh,
)
from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetStatus
from tests.support.factories.assets import (
    build_asset,
    build_blob_ref,
    build_file_meta,
    build_quarantined_asset,
)
from tests.support.factories.security import (
    build_security_policy,
    build_security_report,
    fixed_security_now,
)


def _publishable_pair(*, now: datetime | None = None, size_bytes: int = 1024, **report_overrides):
    now = now or fixed_security_now()
    meta = build_file_meta(size_bytes=size_bytes)
    blob = report_overrides.pop("blob", None) or build_blob_ref()
    asset = build_quarantined_asset(now=now, meta=meta, blob=blob)
    defaults = {
        "blob": asset.blob,
        "scanned_at": now,
        "signature_database_at": now - timedelta(hours=1),
        "scanned_bytes": size_bytes,
    }
    defaults.update(report_overrides)
    report = build_security_report(**defaults)
    return asset, report, now


def test_valid_clean_report_is_publishable():
    asset, report, now = _publishable_pair()
    policy = build_security_policy()

    ensure_publishable(asset, report, policy=policy, now=now)


def test_unknown_scanner_rejected():
    asset, report, now = _publishable_pair(scanner="unknown-scanner")
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="Untrusted"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_outdated_policy_version_requires_rescan():
    asset, report, now = _publishable_pair(policy_version="v0")
    policy = build_security_policy(version="v1")

    with pytest.raises(SecurityPolicyChangedError):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_expired_report_requires_rescan():
    now = fixed_security_now()
    asset, report, _ = _publishable_pair(now=now, scanned_at=now - timedelta(hours=2))
    policy = build_security_policy(max_report_age=timedelta(minutes=30))

    with pytest.raises(SecurityReportExpiredError):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_future_report_timestamp_rejected():
    now = fixed_security_now()
    asset, report, _ = _publishable_pair(now=now, scanned_at=now + timedelta(minutes=1))
    policy = build_security_policy()

    with pytest.raises(SecurityReportExpiredError):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_naive_report_timestamp_rejected():
    asset, report, now = _publishable_pair(scanned_at=datetime(2026, 6, 1, 12, 0, 0))
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="Invalid scan timestamp"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_stale_signature_database_blocks_publish():
    now = fixed_security_now()
    asset, report, _ = _publishable_pair(
        now=now,
        signature_database_at=now - timedelta(days=10),
    )
    policy = build_security_policy(max_signature_age=timedelta(hours=48))

    with pytest.raises(StaleSignatureDatabaseError):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_unknown_signature_database_timestamp_blocks_publish():
    asset, report, now = _publishable_pair()
    report = replace(report, signature_database_at=None)
    policy = build_security_policy()

    with pytest.raises(StaleSignatureDatabaseError, match="unknown"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_incomplete_scanned_bytes_blocks_publish():
    asset, report, now = _publishable_pair(size_bytes=2048, scanned_bytes=1024)
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="not fully transferred"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_missing_sha256_blocks_publish():
    asset, report, now = _publishable_pair(sha256=None)
    policy = build_security_policy(require_sha256=True)

    with pytest.raises(SecurityReportInvalidError, match="SHA-256"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_invalid_sha256_blocks_publish():
    asset, report, now = _publishable_pair(sha256="not-a-hash")
    policy = build_security_policy(require_sha256=True)

    with pytest.raises(SecurityReportInvalidError, match="SHA-256"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_file_size_above_max_is_not_scannable():
    policy = build_security_policy(max_file_size=1024)

    with pytest.raises(SecurityFileSizeExceededError):
        ensure_scannable(size_bytes=1025, policy=policy)


def test_file_size_equal_to_max_is_scannable():
    policy = build_security_policy(max_file_size=1024)

    ensure_scannable(size_bytes=1024, policy=policy)


def test_report_for_other_object_version_blocks_publish():
    blob = build_blob_ref(version_id="v1")
    asset, _, now = _publishable_pair(blob=blob)
    report = build_security_report(
        blob=build_blob_ref(version_id="v2"),
        scanned_at=now,
        signature_database_at=now - timedelta(hours=1),
        scanned_bytes=asset.meta.size_bytes,
    )
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="another blob"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_invalid_policy_configuration_rejected():
    with pytest.raises(ValidationError):
        build_security_policy(allowed_scanners=frozenset())


def test_non_clean_verdict_is_not_publishable():
    asset, report, now = _publishable_pair(verdict=SecurityVerdict.INFECTED, sha256=None)
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="did not pass"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_asset_not_quarantined_is_not_publishable():
    now = fixed_security_now()
    asset = build_asset(status=AssetStatus.READY, meta=build_file_meta(), blob=build_blob_ref())
    report = build_security_report(blob=asset.blob, scanned_at=now)
    policy = build_security_policy()

    with pytest.raises(SecurityReportInvalidError, match="not awaiting publication"):
        ensure_publishable(asset, report, policy=policy, now=now)


def test_negative_size_is_not_scannable():
    policy = build_security_policy()

    with pytest.raises(SecurityFileSizeExceededError):
        ensure_scannable(size_bytes=-1, policy=policy)


def test_naive_signature_database_timestamp_rejected():
    policy = build_security_policy()
    now = fixed_security_now()

    with pytest.raises(SecurityReportInvalidError, match="timezone-aware"):
        ensure_signature_database_fresh(
            datetime(2026, 6, 1, 11, 0, 0),
            policy=policy,
            now=now,
        )


def test_future_signature_database_timestamp_rejected():
    policy = build_security_policy()
    now = fixed_security_now()

    with pytest.raises(SecurityReportInvalidError, match="in the future"):
        ensure_signature_database_fresh(
            now + timedelta(hours=1),
            policy=policy,
            now=now,
        )


def test_sha256_not_required_when_policy_disables_it():
    asset, report, now = _publishable_pair(sha256=None)
    policy = build_security_policy(require_sha256=False)

    ensure_publishable(asset, report, policy=policy, now=now)


def test_uppercase_sha256_is_rejected():
    asset, report, now = _publishable_pair(sha256="A" * 64)
    policy = build_security_policy(require_sha256=True)

    with pytest.raises(SecurityReportInvalidError, match="SHA-256"):
        ensure_publishable(asset, report, policy=policy, now=now)
