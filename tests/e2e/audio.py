"""Synthetic WAV builders for e2e processing tests."""

from __future__ import annotations

import struct


def build_pcm_wav(*, duration_ms: int = 500, sample_rate: int = 16_000, channels: int = 1) -> bytes:
    """Silent PCM16 WAV of the requested duration."""

    n_samples = max(1, sample_rate * duration_ms // 1000)
    data_size = n_samples * channels * 2
    byte_rate = sample_rate * channels * 2
    block_align = channels * 2

    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00" * data_size)


__all__ = ["build_pcm_wav"]
