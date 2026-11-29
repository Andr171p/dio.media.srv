from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOAD_DIR = ROOT / "tests" / "load"
FIXTURES_PATH = LOAD_DIR / "harness" / ".fixtures.json"

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_TOKEN = "load-test-token"
DEFAULT_NAMESPACE = "load-tests"


@dataclass(frozen=True, slots=True)
class SmokeConfig:
    base_url: str = DEFAULT_BASE_URL
    token: str = DEFAULT_TOKEN
    namespace: str = DEFAULT_NAMESPACE
    rate: int = 10
    duration: str = "2m"
    sign_batch_size: int = 25
    asset_pool_size: int = 50
    multipart_part_count: int = 50
    multipart_part_size_bytes: int = 16 * 1024 * 1024


def load_smoke_config() -> SmokeConfig:
    return SmokeConfig(
        base_url=os.getenv("BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        token=os.getenv("TOKEN", DEFAULT_TOKEN),
        namespace=os.getenv("NAMESPACE", DEFAULT_NAMESPACE),
        rate=int(os.getenv("RATE", "10")),
        duration=os.getenv("DURATION", "2m"),
        sign_batch_size=int(os.getenv("BATCH_SIZE", "25")),
        asset_pool_size=int(os.getenv("ASSET_POOL_SIZE", "50")),
        multipart_part_count=int(os.getenv("MULTIPART_PART_COUNT", "50")),
        multipart_part_size_bytes=int(os.getenv("MULTIPART_PART_SIZE_BYTES", str(16 * 1024 * 1024))),
    )
