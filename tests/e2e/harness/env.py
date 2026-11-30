from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def apply_e2e_env() -> None:
    """Loads ``.env`` and applies local-compose overrides used by the managed stack.

    Uses ``override=True`` so pytest ``setdefault`` stubs (e.g. ``S3_ACCESS_KEY=test``)
    cannot shadow compose credentials.
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass

    if not os.getenv("S3_BUCKET"):
        os.environ["S3_BUCKET"] = os.getenv("S3_ORIGINALS_BUCKET", "media-originals")

    os.environ.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
    os.environ.setdefault("CLAMAV_HOST", "localhost")
    # Keep multipart E2E files small (compose-friendly).
    os.environ.setdefault("UPLOAD_MULTIPART_THRESHOLD_BYTES", str(5 * 1024 * 1024))
    os.environ.setdefault("UPLOAD_MULTIPART_PART_SIZE_BYTES", str(5 * 1024 * 1024))

    endpoint = os.getenv("S3_ENDPOINT_URL", "").rstrip("/")
    if endpoint.endswith(":19000"):
        os.environ["S3_ENDPOINT_URL"] = "http://localhost:9000"

    # Presigned browser/client PUTs: prefer direct S3 endpoint in managed E2E so CDN
    # wiring cannot mask credential/signature mismatches during local runs.
    if os.getenv("MEDIA_E2E_DIRECT_S3", "1") == "1":
        os.environ["S3_PUBLIC_ENDPOINT_URL"] = os.getenv(
            "S3_ENDPOINT_URL",
            "http://localhost:9000",
        )
