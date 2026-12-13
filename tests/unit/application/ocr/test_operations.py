"""Гарантии prepare_ocr: mode→ModelRef, MIME и фиксация execution.

Привязка к production defaults (RapidOCR/Yandex) сделала бы тесты хрупкими
при смене провайдеров — используем произвольные тестовые ModelRef.
"""

from __future__ import annotations

import pytest

from src.application.inference import ModelRef
from src.application.ocr.config import OcrConfig
from src.application.ocr.dtos import OcrExecution, OcrSpec
from src.application.ocr.exceptions import UnsupportedOcrInputError
from src.application.ocr.operations import prepare_ocr
from src.application.ocr.types import OcrMode
from tests.support.factories.assets import build_file_meta, build_ready_asset


@pytest.fixture
def fast_model() -> ModelRef:
    return ModelRef(provider="local-test", id="fast-v1")


@pytest.fixture
def accuracy_model() -> ModelRef:
    return ModelRef(provider="cloud-test", id="accurate-v1")


@pytest.fixture
def ocr_config(fast_model: ModelRef, accuracy_model: ModelRef) -> OcrConfig:
    return OcrConfig(fast_model=fast_model, accuracy_model=accuracy_model)


@pytest.fixture
def ready_image_asset():
    return build_ready_asset(meta=build_file_meta(content_type="image/png", filename="shot.png"))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("mode", "expected_attr"),
    [
        (OcrMode.FAST, "fast_model"),
        (OcrMode.ACCURACY, "accuracy_model"),
    ],
)
def test_prepare_ocr_resolves_model_from_config(
    ready_image_asset,
    ocr_config: OcrConfig,
    mode: OcrMode,
    expected_attr: str,
) -> None:
    expected_model = getattr(ocr_config, expected_attr)

    execution = OcrExecution.model_validate(
        prepare_ocr(ready_image_asset, OcrSpec(mode=mode), config=ocr_config)
    )

    assert execution.model == expected_model


@pytest.mark.unit
def test_both_modes_may_share_same_model(ready_image_asset) -> None:
    shared = ModelRef(provider="shared", id="one-model")
    config = OcrConfig(fast_model=shared, accuracy_model=shared)

    fast = OcrExecution.model_validate(prepare_ocr(ready_image_asset, OcrSpec(mode=OcrMode.FAST), config=config))
    accurate = OcrExecution.model_validate(
        prepare_ocr(ready_image_asset, OcrSpec(mode=OcrMode.ACCURACY), config=config)
    )

    assert fast.model == accurate.model == shared


@pytest.mark.unit
@pytest.mark.parametrize(
    "content_type",
    ["image/jpeg", "image/png", "image/webp", "image/bmp", "image/tiff"],
)
def test_prepare_ocr_accepts_supported_mime_types(
    content_type: str,
    ocr_config: OcrConfig,
) -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type=content_type))

    execution = prepare_ocr(asset, OcrSpec(), config=ocr_config)

    assert "model" in execution


@pytest.mark.unit
@pytest.mark.parametrize("content_type", ["application/pdf", "image/gif", "audio/wav", "text/plain"])
def test_prepare_ocr_rejects_unsupported_mime_types(content_type: str, ocr_config: OcrConfig) -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type=content_type))

    with pytest.raises(UnsupportedOcrInputError):
        prepare_ocr(asset, OcrSpec(), config=ocr_config)


@pytest.mark.unit
def test_prepare_ocr_rejects_missing_asset_metadata(ocr_config: OcrConfig) -> None:
    asset = build_ready_asset()
    asset.meta = None

    with pytest.raises(UnsupportedOcrInputError, match="metadata"):
        prepare_ocr(asset, OcrSpec(), config=ocr_config)


@pytest.mark.unit
def test_prepare_ocr_fixes_model_ref_in_execution(ready_image_asset, ocr_config: OcrConfig) -> None:
    execution = OcrExecution.model_validate(
        prepare_ocr(ready_image_asset, OcrSpec(mode=OcrMode.ACCURACY), config=ocr_config)
    )

    assert execution.model == ocr_config.accuracy_model
