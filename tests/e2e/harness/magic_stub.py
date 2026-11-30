"""Install a minimal ``magic`` stub when native libmagic is unavailable (Windows)."""

from __future__ import annotations

import sys
from types import ModuleType


def ensure_libmagic() -> None:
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

        stub.Magic = _Magic  # type: ignore[attr-defined]
        stub.from_buffer = lambda *args, **kwargs: "application/octet-stream"  # type: ignore[attr-defined]
        sys.modules["magic"] = stub
