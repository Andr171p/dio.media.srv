from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .vo import BlobRef


class SecurityVerdict(StrEnum):
    CLEAN = "clean"
    INFECTED = "infected"
    UNSCANNABLE = "unscannable"


@dataclass(frozen=True, slots=True, kw_only=True)
class SecurityReport:
    blob: BlobRef
    verdict: SecurityVerdict

    scanner: str
    scanner_version: str
    policy_version: str

    scanned_at: datetime

    signature: str | None = None
    sha256: str | None = None
