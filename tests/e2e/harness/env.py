from __future__ import annotations

from typing import Literal

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

SIMULATOR_HOST = "127.0.0.1"
SIMULATOR_PORT = int(os.getenv("MEDIA_E2E_SIMULATOR_PORT", "18181"))
SIMULATOR_BASE_URL = f"http://{SIMULATOR_HOST}:{SIMULATOR_PORT}"
E2E_PROVIDER_API_KEY = "e2e-test-key"

ProviderMode = Literal["simulator", "live"]

# Cheap/stable defaults for live smoke + pipeline (override via .env if needed).
LIVE_FAST_MODEL_PROVIDER = "aitunnel"
LIVE_FAST_MODEL_ID = "whisper-1"
LIVE_ACCURATE_MODEL_PROVIDER = "yandex_cloud"
LIVE_ACCURATE_MODEL_ID = "general"


def _configure_providers(providers: ProviderMode) -> None:
    if providers == "simulator":
        # Never leak real paid credentials into managed e2e/load.
        os.environ["AITUNNEL_BASE_URL"] = f"{SIMULATOR_BASE_URL}/v1"
        os.environ["AITUNNEL_API_KEY"] = E2E_PROVIDER_API_KEY
        os.environ["SPEECHKIT_STT_URL"] = SIMULATOR_BASE_URL
        os.environ["SPEECHKIT_OPERATIONS_URL"] = SIMULATOR_BASE_URL
        os.environ["SPEECHKIT_API_KEY"] = E2E_PROVIDER_API_KEY
        os.environ.setdefault("SPEECHKIT_FOLDER_ID", "e2e-folder")
        os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__PROVIDER", "aitunnel")
        os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__ID", "whisper-1")
        os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__PROVIDER", "yandex_cloud")
        os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__ID", "general")
        # OCR e2e без ONNX/платного Yandex: оба режима через HTTP-симулятор.
        os.environ["YANDEX_OCR_ENDPOINT"] = f"{SIMULATOR_BASE_URL}/ocr/v1/recognizeText"
        os.environ["YANDEX_OCR_API_KEY"] = E2E_PROVIDER_API_KEY
        os.environ.setdefault("YANDEX_OCR_FOLDER_ID", "e2e-folder")
        for mode in ("FAST", "ACCURACY"):
            os.environ[f"OCR_{mode}_MODEL__PROVIDER"] = "yandex_cloud"
            os.environ[f"OCR_{mode}_MODEL__ID"] = "page"
        for mode, side, tokens in (("FAST", 1280, 768), ("BALANCED", 1920, 768), ("ACCURACY", 2560, 1536)):
            os.environ[f"VISION_{mode}__MODEL__PROVIDER"] = "aitunnel"
            os.environ[f"VISION_{mode}__MODEL__ID"] = "gemini-3.5-flash-lite"
            os.environ[f"VISION_{mode}__MAX_IMAGE_SIDE"] = str(side)
            os.environ[f"VISION_{mode}__MAX_OUTPUT_TOKENS"] = str(tokens)
    else:
        # Drop simulator overrides left over from a prior apply in this process.
        for key, production in (
            ("AITUNNEL_BASE_URL", "https://api.aitunnel.ru/v1"),
            ("SPEECHKIT_STT_URL", "https://stt.api.cloud.yandex.net"),
            ("SPEECHKIT_OPERATIONS_URL", "https://operation.api.cloud.yandex.net"),
            ("YANDEX_OCR_ENDPOINT", "https://ai.api.cloud.yandex.net/ocr/v1/recognizeText"),
        ):
            current = os.getenv(key, "")
            if not current or SIMULATOR_HOST in current or "localhost" in current or f":{SIMULATOR_PORT}" in current:
                os.environ[key] = production

        os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__PROVIDER", LIVE_FAST_MODEL_PROVIDER)
        os.environ.setdefault("TRANSCRIPTION_FAST_MODEL__ID", LIVE_FAST_MODEL_ID)
        os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__PROVIDER", LIVE_ACCURATE_MODEL_PROVIDER)
        os.environ.setdefault("TRANSCRIPTION_ACCURATE_MODEL__ID", LIVE_ACCURATE_MODEL_ID)
        os.environ.setdefault("OCR_FAST_MODEL__PROVIDER", "rapidocr")
        os.environ.setdefault("OCR_FAST_MODEL__ID", "ppocrv5-eslav-mobile-r1")
        os.environ.setdefault("OCR_ACCURACY_MODEL__PROVIDER", "yandex_cloud")
        os.environ.setdefault("OCR_ACCURACY_MODEL__ID", "page")


def apply_e2e_env(*, providers: ProviderMode | None = None) -> None:
    """Loads ``.env`` and applies local-compose overrides.

    ``providers="simulator"`` (default CI/e2e): force AI Tunnel / SpeechKit onto the
    local HTTP simulator — never send real paid credentials.

    ``providers="live"``: keep real ``AITUNNEL_*`` / ``SPEECHKIT_*`` from the environment
    and pin transcription models to the live smoke defaults unless already set.

    When ``providers`` is omitted, reads ``MEDIA_PROVIDER_MODE`` (set by ManagedStack child
    env) so harness entrypoints that call ``apply_e2e_env()`` at import stay consistent.
    """
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=True)
    except ImportError:
        pass

    if providers is None:
        mode = os.getenv("MEDIA_PROVIDER_MODE", "simulator").strip().lower()
        providers = "live" if mode == "live" else "simulator"

    os.environ["MEDIA_PROVIDER_MODE"] = providers

    if not os.getenv("S3_BUCKET"):
        os.environ["S3_BUCKET"] = os.getenv("S3_ORIGINALS_BUCKET", "media-originals")

    os.environ.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
    os.environ.setdefault("CLAMAV_HOST", "localhost")
    os.environ.setdefault("RABBIT_HOST", "localhost")
    os.environ.setdefault("RABBIT_PORT", "5672")
    os.environ.setdefault("RABBIT_USERNAME", "media")
    os.environ.setdefault("RABBIT_PASSWORD", "media")
    os.environ.setdefault("RABBIT_EXCHANGE", "dios.events")
    os.environ.setdefault("RABBIT_PRODUCER", "dio.media.srv")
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

    _configure_providers(providers)

    # Accept processing jobs in API.
    os.environ["PROCESSING_ENABLED"] = "true"
    os.environ["PROCESSING_ENABLED_OPERATIONS"] = '["transcribe","ocr","vision","video_analysis","frame_extraction"]'
    os.environ.setdefault("PROCESSING_MAX_SOURCE_SIZE_BYTES", str(16 * 1024 * 1024))

    # Silero VAD ONNX (committed under tests/resources; override via env if needed).
    default_vad = ROOT / "tests" / "resources" / "models" / "silero_vad.onnx"
    os.environ.setdefault("SILERO_VAD_MODEL_PATH", str(default_vad))

    # RapidOCR ONNX (local scratch under .models/; download via ModelScope if missing).
    default_rapid = ROOT / ".models" / "rapidocr"
    os.environ.setdefault("RAPID_OCR_MODEL_DIR", str(default_rapid))
