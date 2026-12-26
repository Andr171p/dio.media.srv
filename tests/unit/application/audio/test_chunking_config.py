"""Guarantees AudioChunkingConfig.overlap_ms defaults to 10_000 milliseconds.

The field default is asserted directly so a local AUDIO_CHUNKING_* override
cannot flake CI. If this default regresses, accurate chunking loses the
intended context window used for speaker overlap matching.
"""

from __future__ import annotations

import pytest

from src.application.audio.config import AudioChunkingConfig


@pytest.mark.unit
def test_overlap_ms_field_default_is_10000() -> None:
    assert AudioChunkingConfig.model_fields["overlap_ms"].default == 10_000
