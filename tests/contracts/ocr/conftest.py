"""Контрактные фикстуры для любой реализации ``OcrRecognizer``."""

from __future__ import annotations

import pytest

from src.application.imaging.dtos import PreparedImage
from src.application.ocr.dtos import OcrResult
from tests.support.fakes.recognizers import FakeOcrRecognizer


@pytest.fixture
def prepared_image() -> PreparedImage:
    return PreparedImage(content=b"\x89PNG\r\n\x1a\n", mime_type="image/png", width=100, height=50)


@pytest.fixture
def empty_text_recognizer() -> FakeOcrRecognizer:
    return FakeOcrRecognizer(result=OcrResult(text="", width=100, height=50, lines=()))


@pytest.fixture
def success_recognizer() -> FakeOcrRecognizer:
    return FakeOcrRecognizer(text="contract-ok")
