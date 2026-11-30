import re
from datetime import datetime, timedelta

from src.domain.assets import Asset, AssetStatus
from src.domain.assets.security import SecurityReport, SecurityVerdict

from .config import SecurityPolicyConfig
from .exceptions import (
    SecurityFileSizeExceededError,
    SecurityPolicyChangedError,
    SecurityReportExpiredError,
    SecurityReportInvalidError,
    StaleSignatureDatabaseError,
)


def ensure_scannable(*, size_bytes: int, policy: SecurityPolicyConfig) -> None:
    if not 0 <= size_bytes <= policy.max_file_size:
        raise SecurityFileSizeExceededError("Content exceeds security policy limits.")


def ensure_signature_database_fresh(
    database_at: datetime | None,
    *,
    policy: SecurityPolicyConfig,
    now: datetime,
) -> None:
    if database_at is None:
        raise StaleSignatureDatabaseError("Signature database timestamp is unknown.")

    if database_at.tzinfo is None or database_at.utcoffset() is None:
        raise SecurityReportInvalidError("Signature database timestamp must be timezone-aware.")

    age = now - database_at

    if age < -timedelta(minutes=5):
        raise SecurityReportInvalidError("Signature database timestamp is in the future.")

    if age > policy.max_signature_age:
        raise StaleSignatureDatabaseError("Signature database is outdated.")


def ensure_publishable(  # noqa: C901
    asset: Asset,
    report: SecurityReport,
    *,
    policy: SecurityPolicyConfig,
    now: datetime,
) -> None:
    """Проверяет допустимость публикации ``Asset``."""

    if asset.status is not AssetStatus.QUARANTINED:
        raise SecurityReportInvalidError("Asset is not awaiting publication.")

    if asset.blob is None or asset.meta is None:
        raise SecurityReportInvalidError("Asset has no accepted content.")

    if report.blob != asset.blob:
        raise SecurityReportInvalidError("Security report belongs to another blob.")

    if report.verdict is not SecurityVerdict.CLEAN:
        raise SecurityReportInvalidError("Content did not pass security checks.")

    if report.scanner not in policy.allowed_scanners:
        raise SecurityReportInvalidError("Untrusted malware scanner.")

    if report.policy_version != policy.version:
        raise SecurityPolicyChangedError()

    if report.scanned_at.tzinfo is None or report.scanned_at.utcoffset() is None:
        raise SecurityReportInvalidError("Invalid scan timestamp.")

    age = now - report.scanned_at

    if not timedelta() <= age <= policy.max_report_age:
        raise SecurityReportExpiredError()

    ensure_scannable(size_bytes=asset.meta.size_bytes, policy=policy)

    if report.scanned_bytes != asset.meta.size_bytes:
        raise SecurityReportInvalidError("Content was not fully transferred to the scanner.")

    ensure_signature_database_fresh(report.signature_database_at, policy=policy, now=now)

    if policy.require_sha256 and (report.sha256 is None or not re.fullmatch(r"[0-9a-f]{64}", report.sha256)):
        raise SecurityReportInvalidError("A valid SHA-256 checksum is required.")
