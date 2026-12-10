from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

SIMULATOR_HOST = "127.0.0.1"
SIMULATOR_PORT = int(os.getenv("MEDIA_E2E_SIMULATOR_PORT", "18181"))
SIMULATOR_BASE_URL = f"http://{SIMULATOR_HOST}:{SIMULATOR_PORT}"
E2E_PROVIDER_API_KEY = "e2e-test-key"


def apply_e2e_env() -> None:
    """Loads ``.env`` and applies local-compose + provider-simulator overrides."""
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass

    if not os.getenv("S3_BUCKET"):
        os.environ["S3_BUCKET"] = os.getenv("S3_ORIGINALS_BUCKET", "media-originals")

    os.environ.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
    os.environ.setdefault("CLAMAV_HOST", "localhost")
    os.environ.setdefault("UPLOAD_MULTIPART_THRESHOLD_BYTES", str(5 * 1024 * 1024))
    os.environ.setdefault("UPLOAD_MULTIPART_PART_SIZE_BYTES", str(5 * 1024 * 1024))

    endpoint = os.getenv("S3_ENDPOINT_URL", "").rstrip("/")
    if endpoint.endswith(":19000"):
        os.environ["S3_ENDPOINT_URL"] = "http://localhost:9000"

    if os.getenv("MEDIA_E2E_DIRECT_S3", "1") == "1":
        os.environ["S3_PUBLIC_ENDPOINT_URL"] = os.getenv(
            "S3_ENDPOINT_URL",
            "http://localhost:9000",
        )

    # Provider simulator (never real paid credentials in managed e2e).
    os.environ["AITUNNEL_BASE_URL"] = f"{SIMULATOR_BASE_URL}/v1"
    os.environ["AITUNNEL_API_KEY"] = E2E_PROVIDER_API_KEY
    os.environ["SPEECHKIT_STT_URL"] = SIMULATOR_BASE_URL
    os.environ["SPEECHKIT_OPERATIONS_URL"] = SIMULATOR_BASE_URL
    os.environ["SPEECHKIT_API_KEY"] = E2E_PROVIDER_API_KEY
    os.environ.setdefault("SPEECHKIT_FOLDER_ID", "e2e-folder")

    # Transcription routing models (provider ids match simulator registries).
    os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__PROVIDER", "aitunnel")
    os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__ID", "whisper-1")
    os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__PROVIDER", "yandex_cloud")
    os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__ID", "general")

    # Accept transcribe jobs in API.
    os.environ["PROCESSING_ENABLED"] = "true"
    os.environ["PROCESSING_ENABLED_OPERATIONS"] = '["transcribe"]'

    # Silero VAD ONNX (committed under tests/resources; override via env if needed).
    default_vad = ROOT / "tests" / "resources" / "models" / "silero_vad.onnx"
    os.environ.setdefault("SILERO_VAD_MODEL_PATH", str(default_vad))
