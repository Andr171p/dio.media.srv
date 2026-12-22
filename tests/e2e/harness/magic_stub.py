"""Install a minimal ``magic`` stub when native libmagic is unavailable (Windows)."""

from __future__ import annotations

import sys
from types import ModuleType


def sniff_mime(buffer: bytes) -> str:
    """Header-based MIME sniff for common media formats used in e2e."""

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
    if buffer[4:8] == b"ftyp":
        return "video/quicktime" if buffer[8:12] == b"qt  " else "video/mp4"
    return "application/octet-stream"


def ensure_libmagic() -> None:
    try:
        import magic

        magic.Magic(mime=True).from_buffer(b"\x89PNG\r\n\x1a\n")
    except Exception:
        stub = ModuleType("magic")

        class _Magic:
            def __init__(self, *args, **kwargs) -> None:
                pass

            def from_buffer(self, data: bytes = b"", *_args, **_kwargs) -> str:
                return sniff_mime(bytes(data) if data is not None else b"")

        stub.Magic = _Magic  # type: ignore[attr-defined]
        stub.from_buffer = (  # type: ignore[attr-defined]
            lambda data=b"", *_a, **_k: sniff_mime(bytes(data) if data is not None else b"")
        )
        sys.modules["magic"] = stub
