"""Minimal WAV duration helpers for chunk-aware synthetic transcripts."""

from __future__ import annotations

import struct
from base64 import b64decode


def duration_ms_from_wav_bytes(payload: bytes) -> int:
    """Return duration in ms for PCM WAV; fallback 1000 ms if unreadable."""

    if len(payload) < 44 or payload[0:4] != b"RIFF" or payload[8:12] != b"WAVE":
        return 1000

    offset = 12
    sample_rate = 16_000
    channels = 1
    bits_per_sample = 16
    data_size = max(0, len(payload) - 44)

    while offset + 8 <= len(payload):
        chunk_id = payload[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", payload, offset + 4)[0]
        offset += 8
        if chunk_id == b"fmt " and chunk_size >= 16:
            channels = struct.unpack_from("<H", payload, offset + 2)[0]
            sample_rate = struct.unpack_from("<I", payload, offset + 4)[0]
            bits_per_sample = struct.unpack_from("<H", payload, offset + 14)[0]
        elif chunk_id == b"data":
            data_size = chunk_size
            break
        offset += chunk_size

    bytes_per_sec = max(1, sample_rate * channels * max(1, bits_per_sample // 8))
    return max(1, int(data_size * 1000 / bytes_per_sec))


def duration_ms_from_base64_wav(content_b64: str) -> int:
    try:
        return duration_ms_from_wav_bytes(b64decode(content_b64))
    except Exception:
        return 1000


__all__ = ["duration_ms_from_base64_wav", "duration_ms_from_wav_bytes"]
