"""Guarantees Yandex OCR rejects unsupported input before a paid recognize call."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from src.application.images.dtos import PreparedImage
from src.application.ocr.exceptions import (
    UnsupportedOcrConfigurationError,
    UnsupportedOcrInputError,
    UnsupportedOcrLanguageError,
)
from src.infra.providers.yandex_cloud.ocr.config import YandexOcrConfig
from src.infra.providers.yandex_cloud.ocr.sync import YandexOcrRecognizer


def _recognizer() -> YandexOcrRecognizer:
    return YandexOcrRecognizer(
        YandexOcrConfig(api_key=SecretStr("test-key"), folder_id="folder"),
    )


def _image(**overrides: object) -> PreparedImage:
    values: dict[str, object] = {
        "content": b"\x89PNG",
        "mime_type": "image/png",
        "width": 100,
        "height": 100,
    }
    values.update(overrides)
    return PreparedImage(**values)  # type: ignore[arg-type]


@pytest.mark.unit
def test_validate_accepts_supported_configuration() -> None:
    _recognizer().validate(_image(), model="page", languages=("ru", "en"))


@pytest.mark.unit
def test_validate_rejects_unsupported_model() -> None:
    with pytest.raises(UnsupportedOcrConfigurationError):
        _recognizer().validate(_image(), model="unknown", languages=("ru",))


@pytest.mark.unit
def test_validate_rejects_unsupported_languages() -> None:
    with pytest.raises(UnsupportedOcrLanguageError):
        _recognizer().validate(_image(), model="page", languages=("zz",))


@pytest.mark.unit
def test_validate_rejects_empty_image() -> None:
    with pytest.raises(UnsupportedOcrInputError):
        _recognizer().validate(_image(content=b""), model="page", languages=("ru",))
