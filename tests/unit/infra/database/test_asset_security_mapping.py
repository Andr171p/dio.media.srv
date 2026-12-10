from datetime import UTC, datetime, timedelta

from src.domain.assets.security import SecurityVerdict
from src.domain.assets.types import AssetFailureReason, AssetStatus
from src.infra.database.repositories.asset import (
    AssetMapper,
    security_report_from_json,
    security_report_to_json,
)
from tests.support.factories.assets import build_blob_ref, build_file_meta, build_quarantined_asset
from tests.support.factories.security import build_security_report


def test_security_report_json_roundtrip():
    now = datetime(2026, 11, 30, 12, 30, 45, 123456, tzinfo=UTC)
    report = build_security_report(
        blob=build_blob_ref(version_id="v1"),
        verdict=SecurityVerdict.CLEAN,
        scanned_at=now,
        signature_database_at=now - timedelta(hours=2),
        scanned_bytes=2048,
        sha256="b" * 64,
    )

    restored = security_report_from_json(security_report_to_json(report))

    assert restored == report


def test_security_report_json_none():
    assert security_report_to_json(None) is None
    assert security_report_from_json(None) is None


def test_asset_mapper_persists_security_fields():
    now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    asset = build_quarantined_asset(now=now, blob=build_blob_ref(version_id="v9"), meta=build_file_meta())
    report = build_security_report(
        blob=asset.blob,
        verdict=SecurityVerdict.INFECTED,
        scanned_at=now,
        signature="Eicar-Test-Signature",
        sha256=None,
    )
    asset.reject(now=now, report=report)

    mapper = AssetMapper()
    orm = mapper.to_model(asset)
    restored = mapper.from_model(orm)

    assert restored.status is AssetStatus.REJECTED
    assert restored.failure_reason is AssetFailureReason.MALWARE_DETECTED
    assert restored.security_report == report
