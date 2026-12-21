"""Гарантии mapping RapidOCROutput → OcrResult без реального ONNX."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.application.images.dtos import PreparedImage
from src.infra.providers.rapidocr.builders import map_result


def _image() -> PreparedImage:
    return PreparedImage(content=b"png", mime_type="image/png", width=100, height=50)


@pytest.mark.unit
def test_map_empty_output() -> None:
    output = SimpleNamespace(boxes=None, txts=None, scores=None)

    result = map_result(output, _image())  # type: ignore[arg-type]

    assert result.text == ""
    assert result.lines == ()


@pytest.mark.unit
def test_map_rejects_invalid_confidence() -> None:
    output = SimpleNamespace(
        boxes=[[[0, 0], [10, 0], [10, 10], [0, 10]]],
        txts=["hi"],
        scores=[1.5],
    )

    with pytest.raises(RuntimeError, match="confidence"):
        map_result(output, _image())  # type: ignore[arg-type]


@pytest.mark.unit
def test_map_rejects_mismatched_lengths() -> None:
    output = SimpleNamespace(
        boxes=[[[0, 0], [10, 0], [10, 10]]],
        txts=["a", "b"],
        scores=[0.9],
    )

    with pytest.raises(RuntimeError, match="Inconsistent"):
        map_result(output, _image())  # type: ignore[arg-type]


@pytest.mark.unit
def test_map_normalizes_coordinates() -> None:
    output = SimpleNamespace(
        boxes=[[[0, 0], [100, 0], [100, 50], [0, 50]]],
        txts=["ok"],
        scores=[0.9],
    )

    result = map_result(output, _image())  # type: ignore[arg-type]

    assert result.text == "ok"
    assert result.lines[0].polygon[1] == result.lines[0].polygon[1]
    assert result.lines[0].polygon[1].x == 1.0
    assert result.lines[0].polygon[2].y == 1.0
