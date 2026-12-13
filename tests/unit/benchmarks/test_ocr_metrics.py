"""Гарантии метрик OCR benchmark (CER/WER/identifier recall)."""

from __future__ import annotations

import pytest

from tests.benchmarks.ocr.metrics import (
    character_error_rate,
    exact_identifier_match,
    word_error_rate_tokens,
)


@pytest.mark.unit
def test_cer_exact_match_is_zero() -> None:
    assert character_error_rate("ERR-10427", "ERR-10427") == 0.0


@pytest.mark.unit
def test_cer_detects_single_digit_error() -> None:
    # 1 символ из 9 → ~0.11
    assert character_error_rate("ERR-10427", "ERR-10421") == pytest.approx(1 / 9)


@pytest.mark.unit
def test_identifier_recall() -> None:
    assert exact_identifier_match(["ERR-10427", "УТ-001-2026"], "Ошибка ERR-10427 в УТ-001-2026") == 1.0
    assert exact_identifier_match(["ERR-10427", "УТ-001-2026"], "Ошибка ERR-10421") == 0.0


@pytest.mark.unit
def test_wer_tokens() -> None:
    assert word_error_rate_tokens("hello world", "hello world") == 0.0
    assert word_error_rate_tokens("hello world", "hello there") == pytest.approx(0.5)
