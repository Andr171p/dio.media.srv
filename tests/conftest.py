import os
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_libmagic() -> None:
    """python-magic needs a native lib; stub it when unavailable (typical on Windows unit runs)."""
    try:
        import magic

        magic.Magic(mime=True).from_buffer(b"test")
    except Exception:
        stub = ModuleType("magic")

        class _Magic:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def from_buffer(self, *_args, **_kwargs) -> str:
                return "application/octet-stream"

        stub.Magic = _Magic
        stub.from_buffer = lambda *args, **kwargs: "application/octet-stream"
        sys.modules["magic"] = stub


_ensure_libmagic()

# Defaults so module-level Postgres/S3/IAM configs can import during collection.
os.environ.setdefault("SRV_IAM_BASE_URL", "http://iam.test")
os.environ.setdefault("S3_ACCESS_KEY", "test")
os.environ.setdefault("S3_SECRET_KEY", "test")
os.environ.setdefault("S3_BUCKET", "media-originals")

pytest_plugins = [
    "tests.fixtures.database",
    "tests.fixtures.storage",
    "tests.fixtures.auth",
    "tests.fixtures.application",
]
