import os
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _sniff_mime(buffer: bytes) -> str:
    """Минимальный fallback MIME-sniff для Windows без libmagic (e2e/unit)."""

    if buffer.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if buffer.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if buffer.startswith(b"RIFF") and b"WEBP" in buffer[:16]:
        return "image/webp"
    if buffer.startswith(b"BM"):
        return "image/bmp"
    if buffer.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if buffer.startswith(b"RIFF") and b"WAVE" in buffer[:16]:
        return "audio/wav"
    if buffer.startswith(b"ID3") or buffer[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}:
        return "audio/mpeg"
    return "application/octet-stream"


def _ensure_libmagic() -> None:
    """python-magic needs a native lib; stub it when unavailable (typical on Windows unit runs)."""
    try:
        import magic

        magic.Magic(mime=True).from_buffer(b"\x89PNG\r\n\x1a\n")
    except Exception:
        stub = ModuleType("magic")

        class _Magic:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def from_buffer(self, data: bytes = b"", *_args, **_kwargs) -> str:
                return _sniff_mime(bytes(data) if data is not None else b"")

        stub.Magic = _Magic
        stub.from_buffer = lambda data=b"", *_a, **_k: _sniff_mime(bytes(data) if data is not None else b"")
        sys.modules["magic"] = stub


_ensure_libmagic()

# Defaults so module-level Postgres/S3/IAM configs can import during collection.
os.environ.setdefault("SRV_IAM_BASE_URL", "http://iam.test")
os.environ.setdefault("S3_ACCESS_KEY", "test")
os.environ.setdefault("S3_SECRET_KEY", "test")
os.environ.setdefault("S3_BUCKET", "media-originals")
os.environ.setdefault("RABBIT_HOST", "localhost")
os.environ.setdefault("RABBIT_PORT", "5672")
os.environ.setdefault("RABBIT_USERNAME", "media")
os.environ.setdefault("RABBIT_PASSWORD", "media")
os.environ.setdefault("RABBIT_EXCHANGE", "dios.events")
os.environ.setdefault("RABBIT_PRODUCER", "dio.media.srv")

pytest_plugins = [
    "tests.fixtures.database",
    "tests.fixtures.storage",
    "tests.fixtures.auth",
    "tests.fixtures.application",
    "tests.fixtures.rabbitmq",
]
