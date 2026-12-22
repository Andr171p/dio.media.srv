"""Гарантии детектора изменений кадров ``pixel_mae.compare`` (MAE по пикселям и тайлам).

Проверяется, что:
- ``global_score`` — средняя абсолютная разница по всем пикселям и каналам, нормированная на 255;
- ``local_score`` нормируется на реальную площадь тайла, включая неполные тайлы на правом и нижнем краях
  миниатюры, размеры которой не кратны ``tile_size``;
- идентичные кадры дают нулевые оценки;
- смена размеров миниатюры или исходного разрешения считается сменой геометрии с максимальными оценками;
- неположительный ``tile_size`` отклоняется.

Провал означает пропуск изменений у края кадра (субтитры, бегущая строка, водяные знаки)
или ложные срабатывания, тратящие бюджет платных OCR/Vision-вызовов.
"""

from __future__ import annotations

import numpy as np
import pytest

from src.application.video.dtos import FrameSignature
from src.infra.video.scd import pixel_mae

pytestmark = pytest.mark.unit

TILE_SIZE = 16


def _signature(pixels: np.ndarray, *, source_width: int = 1920, source_height: int = 1080) -> FrameSignature:
    height, width, _ = pixels.shape
    return FrameSignature(
        width=width,
        height=height,
        source_width=source_width,
        source_height=source_height,
        rgb=pixels.astype(np.uint8).tobytes(),
    )


def _black(width: int, height: int) -> np.ndarray:
    return np.zeros((height, width, 3), dtype=np.uint8)


# --- Локальная оценка по тайлам ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("width", "height", "rows", "cols"),
    [
        pytest.param(384, 216, slice(208, 216), slice(0, 16), id="bottom-edge-16x8"),
        pytest.param(200, 128, slice(0, 16), slice(192, 200), id="right-edge-8x16"),
        pytest.param(200, 120, slice(112, 120), slice(192, 200), id="corner-8x8"),
    ],
)
def test_local_score_normalized_by_real_area_when_edge_tile_is_partial(
    width: int,
    height: int,
    rows: slice,
    cols: slice,
) -> None:
    before = _black(width, height)
    after = before.copy()
    after[rows, cols] = 255

    difference = pixel_mae.compare(_signature(before), _signature(after), tile_size=TILE_SIZE)

    assert difference.local_score == pytest.approx(1.0)
    assert difference.geometry_changed is False


def test_local_score_is_one_when_interior_tile_fully_changed() -> None:
    before = _black(384, 216)
    after = before.copy()
    after[32:48, 64:80] = 255

    difference = pixel_mae.compare(_signature(before), _signature(after), tile_size=TILE_SIZE)

    assert difference.local_score == pytest.approx(1.0)
    assert difference.global_score == pytest.approx(256 / (384 * 216))


def test_local_score_is_half_when_half_of_interior_tile_changed() -> None:
    before = _black(384, 216)
    after = before.copy()
    after[32:40, 64:80] = 255

    difference = pixel_mae.compare(_signature(before), _signature(after), tile_size=TILE_SIZE)

    assert difference.local_score == pytest.approx(0.5)


def test_local_score_is_max_over_tiles() -> None:
    before = _black(64, 64)
    after = before.copy()
    after[0:16, 0:16] = 51
    after[48:64, 48:64] = 204

    difference = pixel_mae.compare(_signature(before), _signature(after), tile_size=TILE_SIZE)

    assert difference.local_score == pytest.approx(204 / 255)


# --- Глобальная оценка ---------------------------------------------------------------------------


def test_global_score_equals_mean_absolute_difference_over_pixels_and_channels() -> None:
    before = np.array([[[0, 0, 0], [100, 100, 100]]], dtype=np.uint8)
    after = np.array([[[30, 60, 90], [90, 100, 110]]], dtype=np.uint8)

    difference = pixel_mae.compare(_signature(before), _signature(after), tile_size=TILE_SIZE)

    expected = (30 + 60 + 90 + 10 + 0 + 10) / 6 / 255
    assert difference.global_score == pytest.approx(expected, rel=1e-6)
    assert difference.local_score == pytest.approx(expected, rel=1e-6)


def test_global_score_symmetric_when_frames_swapped() -> None:
    first = np.full((32, 32, 3), 40, dtype=np.uint8)
    second = np.full((32, 32, 3), 200, dtype=np.uint8)

    forward = pixel_mae.compare(_signature(first), _signature(second), tile_size=TILE_SIZE)
    backward = pixel_mae.compare(_signature(second), _signature(first), tile_size=TILE_SIZE)

    assert forward == backward
    assert forward.global_score == pytest.approx(160 / 255)


# --- Идентичные кадры ----------------------------------------------------------------------------


def test_scores_are_zero_when_frames_identical() -> None:
    pixels = np.random.default_rng(seed=7).integers(0, 256, size=(216, 384, 3), dtype=np.uint8)

    difference = pixel_mae.compare(_signature(pixels), _signature(pixels.copy()), tile_size=TILE_SIZE)

    assert difference.global_score == 0.0
    assert difference.local_score == 0.0
    assert difference.geometry_changed is False


# --- Смена геометрии -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source_width", "source_height"),
    [
        pytest.param(1280, 1080, id="source-width"),
        pytest.param(1920, 720, id="source-height"),
    ],
)
def test_geometry_changed_when_source_resolution_differs(source_width: int, source_height: int) -> None:
    pixels = _black(384, 216)

    difference = pixel_mae.compare(
        _signature(pixels),
        _signature(pixels, source_width=source_width, source_height=source_height),
        tile_size=TILE_SIZE,
    )

    assert difference.geometry_changed is True
    assert difference.global_score == 1.0
    assert difference.local_score == 1.0


@pytest.mark.parametrize(
    ("width", "height"),
    [
        pytest.param(384, 288, id="thumbnail-height"),
        pytest.param(288, 216, id="thumbnail-width"),
    ],
)
def test_geometry_changed_when_thumbnail_size_differs(width: int, height: int) -> None:
    difference = pixel_mae.compare(
        _signature(_black(384, 216)),
        _signature(_black(width, height)),
        tile_size=TILE_SIZE,
    )

    assert difference.geometry_changed is True
    assert difference.global_score == 1.0
    assert difference.local_score == 1.0


# --- Валидация -----------------------------------------------------------------------------------


@pytest.mark.parametrize("tile_size", [0, -16])
def test_non_positive_tile_size_rejected(tile_size: int) -> None:
    pixels = _signature(_black(32, 32))

    with pytest.raises(ValueError, match="Tile size"):
        pixel_mae.compare(pixels, pixels, tile_size=tile_size)
