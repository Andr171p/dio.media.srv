"""Гарантии точной нормализации presentation timestamp кадра в миллисекунды от начала записи.

Проверяется, что:
- отсутствующий PTS / time base и неположительный time base отклоняются ``InvalidVideoTimestampError``;
- смещение начала потока (MPEG-TS start_time, отрицательный origin из edit list) вычитается точно;
- вычисление ведётся в рациональной арифметике: на двухчасовом NTSC-видео (29.97 fps) нет накопленного дрейфа;
- округление всегда вниз (к -inf), в том числе для отрицательных значений.

Провал означает рассинхронизацию OCR/Vision-кадров с транскриптом и ``TimeRange``
или нестабильные тайм-коды между повторными подготовками одного и того же видео.
"""

from __future__ import annotations

import math
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from src.application.video.exceptions import InvalidVideoTimestampError
from src.application.video.timestamps import normalize_timestamp_ms

pytestmark = pytest.mark.unit

TWO_HOURS_NTSC_FRAMES = 215_784


def _exact_floor_ms(pts: int, time_base: Fraction, origin_us: int) -> int:
    return math.floor(pts * time_base * 1000 - Fraction(origin_us, 1000))


# --- Некорректные входные данные -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("pts", "time_base"),
    [
        pytest.param(None, Fraction(1, 90_000), id="missing-pts"),
        pytest.param(90_000, None, id="missing-time-base"),
    ],
)
def test_missing_timestamp_rejected(pts: int | None, time_base: Fraction | None) -> None:
    with pytest.raises(InvalidVideoTimestampError, match="missing"):
        normalize_timestamp_ms(pts, time_base, origin_us=0)


@pytest.mark.parametrize("time_base", [Fraction(0), Fraction(-1, 90_000)], ids=["zero", "negative"])
def test_non_positive_time_base_rejected(time_base: Fraction) -> None:
    with pytest.raises(InvalidVideoTimestampError, match="time base"):
        normalize_timestamp_ms(90_000, time_base, origin_us=0)


# --- Смещение начала потока ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pts", "expected_ms"),
    [
        pytest.param(126_000, 0, id="stream-start"),
        pytest.param(126_090, 1, id="one-ms-after-start"),
        pytest.param(216_000, 1_000, id="one-second-after-start"),
    ],
)
def test_positive_origin_subtracted_when_stream_starts_late(pts: int, expected_ms: int) -> None:
    timestamp_ms = normalize_timestamp_ms(pts, Fraction(1, 90_000), origin_us=1_400_000)

    assert timestamp_ms == expected_ms


@pytest.mark.parametrize(
    ("pts", "expected_ms"),
    [
        pytest.param(0, 33, id="first-frame"),
        pytest.param(1_001, 66, id="second-frame"),
    ],
)
def test_negative_origin_shifts_forward_when_edit_list_starts_before_zero(pts: int, expected_ms: int) -> None:
    timestamp_ms = normalize_timestamp_ms(pts, Fraction(1, 30_000), origin_us=-33_367)

    assert timestamp_ms == expected_ms


# --- Отсутствие накопленного дрейфа --------------------------------------------------------------


@pytest.mark.parametrize(
    ("time_base", "pts_per_frame"),
    [
        pytest.param(Fraction(1, 90_000), 3_003, id="mpeg-90khz"),
        pytest.param(Fraction(1001, 30_000), 1, id="ntsc-frame-rate"),
        pytest.param(Fraction(1, 30_000), 1_001, id="ntsc-30khz"),
    ],
)
def test_ntsc_frames_match_exact_rational_time_over_two_hours(time_base: Fraction, pts_per_frame: int) -> None:
    frames = [*range(0, TWO_HOURS_NTSC_FRAMES, 97), TWO_HOURS_NTSC_FRAMES]

    actual = [normalize_timestamp_ms(frame * pts_per_frame, time_base, origin_us=0) for frame in frames]

    expected = [math.floor(Fraction(frame * 1001 * 1000, 30_000)) for frame in frames]
    assert actual == expected
    assert actual[-1] == 7_199_992


@settings(max_examples=200, deadline=None)
@given(
    pts=st.integers(min_value=-(10**12), max_value=10**12),
    numerator=st.integers(min_value=1, max_value=1_001),
    denominator=st.integers(min_value=1, max_value=1_000_000),
    origin_us=st.integers(min_value=-(10**10), max_value=10**10),
)
def test_timestamp_equals_floor_of_exact_rational_time(
    pts: int,
    numerator: int,
    denominator: int,
    origin_us: int,
) -> None:
    time_base = Fraction(numerator, denominator)

    timestamp_ms = normalize_timestamp_ms(pts, time_base, origin_us=origin_us)

    assert timestamp_ms == _exact_floor_ms(pts, time_base, origin_us)


# --- Округление ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pts", "time_base", "origin_us", "expected_ms"),
    [
        pytest.param(999, Fraction(1, 1_000_000), 0, 0, id="0.999ms-floors-to-0"),
        pytest.param(89, Fraction(1, 90_000), 0, 0, id="0.989ms-floors-to-0"),
        pytest.param(90, Fraction(1, 90_000), 0, 1, id="exact-1ms"),
        pytest.param(1_999, Fraction(1, 1_000_000), 0, 1, id="1.999ms-floors-to-1"),
        pytest.param(-1, Fraction(1, 90_000), 0, -1, id="negative-pts-floors-to-minus-inf"),
        pytest.param(0, Fraction(1, 90_000), 1, -1, id="origin-after-pts-floors-to-minus-inf"),
        pytest.param(-90, Fraction(1, 90_000), 0, -1, id="exact-minus-1ms"),
    ],
)
def test_timestamp_rounded_down_towards_negative_infinity(
    pts: int,
    time_base: Fraction,
    origin_us: int,
    expected_ms: int,
) -> None:
    timestamp_ms = normalize_timestamp_ms(pts, time_base, origin_us=origin_us)

    assert timestamp_ms == expected_ms
