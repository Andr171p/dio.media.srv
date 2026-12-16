"""Reusable synthetic Vision input with no external assets or runtime imaging dependency."""

import struct
import zlib


def build_vision_png(width: int = 96, height: int = 64) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    top = b"\x00" + bytes((29, 88, 129)) * width
    body = b"\x00" + bytes((240, 242, 245)) * width
    pixels = top * (height // 4) + body * (height - height // 4)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
