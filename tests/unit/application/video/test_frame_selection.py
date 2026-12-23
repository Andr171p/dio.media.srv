"""Гарантии отбора кадров ``FrameSelector`` для визуального анализа видео.

Проверяется, что:
- изменения внутри ``min_selection_interval_ms`` от последнего выбранного кадра подавляются (анти-спам);
- статичная сцена всё равно наблюдается раз в ``refresh_interval_ms`` (PERIODIC);
- якорь сравнения сдвигается только при выборе кадра, поэтому медленный дрейф изображения
  в итоге обнаруживается;
- приоритет причин выбора стабилен: GEOMETRY > GLOBAL > LOCAL > PERIODIC > COVERAGE;
- лимит ``max_selected_frames`` не превышается и сигнализируется через ``budget_exhausted``;
- дубликаты и нарушения порядка тайм-кодов не порождают лишних выборов.

Провал означает либо лавину платных OCR/Vision-вызовов на динамичном видео,
либо «слепые» участки ролика, где изменения на экране не попадают в анализ.
"""

from __future__ import annotations

import numpy as np
import pytest
from pydantic import ValidationError

from src.application.video.dtos import FrameDifference, FrameSelection, FrameSignature, SamplingPolicy
from src.application.video.sampling import FrameSelector
from src.application.video.types import FrameSelectionReason
from src.infra.video.scd import pixel_mae

pytestmark = pytest.mark.unit

MIN_SELECTION_INTERVAL_MS = 1_000
REFRESH_INTERVAL_MS = 10_000
GLOBAL_THRESHOLD = 0.1
LOCAL_THRESHOLD = 0.3

NO_CHANGE = FrameDifference(global_score=0.0, local_score=0.0)
FULL_CHANGE = FrameDifference(global_score=1.0, local_score=1.0)


class _FixedDifferenceDetector:
    def __init__(self, difference: FrameDifference) -> None:
        self.difference = difference

    def compare(self, previous: FrameSignature, current: FrameSignature, *, tile_size: int) -> FrameDifference:
        del previous, current, tile_size
        return self.difference


def _policy(**overrides: int | float) -> SamplingPolicy:
    values: dict[str, int | float] = {
        "candidate_interval_ms": 500,
        "min_selection_interval_ms": MIN_SELECTION_INTERVAL_MS,
        "refresh_interval_ms": REFRESH_INTERVAL_MS,
        "global_change_threshold": GLOBAL_THRESHOLD,
        "local_change_threshold": LOCAL_THRESHOLD,
        "max_selected_frames": 100,
    }
    values.update(overrides)
    return SamplingPolicy(**values)


def _signature(pixels: np.ndarray) -> FrameSignature:
    height, width, _ = pixels.shape
    return FrameSignature(
        width=width,
        height=height,
        source_width=width * 10,
        source_height=height * 10,
        rgb=pixels.astype(np.uint8).tobytes(),
    )


def _gray(value: int) -> FrameSignature:
    return _signature(np.full((32, 32, 3), value, dtype=np.uint8))


def _selector(difference: FrameDifference = NO_CHANGE, **overrides: int | float) -> FrameSelector:
    selector = FrameSelector(_policy(**overrides), _FixedDifferenceDetector(difference))
    selector.consider(0, _gray(0))
    return selector


# --- Первый кадр ----------------------------------------------------------------------------------


def test_first_frame_selected_as_initial() -> None:
    selector = FrameSelector(_policy(), _FixedDifferenceDetector(NO_CHANGE))

    selection = selector.consider(0, _gray(0))

    assert selection.reason is FrameSelectionReason.INITIAL
    assert selector.selected_count == 1


def test_first_frame_selected_as_initial_when_coverage_forced() -> None:
    selector = FrameSelector(_policy(), _FixedDifferenceDetector(NO_CHANGE))

    selection = selector.consider(5_000, _gray(0), force_coverage=True)

    assert selection.reason is FrameSelectionReason.INITIAL


# --- Анти-спам: минимальный интервал между выбранными кадрами ------------------------------------


@pytest.mark.parametrize("elapsed_ms", [1, 500, MIN_SELECTION_INTERVAL_MS - 1])
def test_change_suppressed_when_within_min_selection_interval(elapsed_ms: int) -> None:
    selector = _selector(FULL_CHANGE)

    selection = selector.consider(elapsed_ms, _gray(255))

    assert selection == FrameSelection()
    assert selector.selected_count == 1


def test_change_selected_when_min_selection_interval_reached() -> None:
    selector = _selector(FULL_CHANGE)

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS, _gray(255))

    assert selection.reason is FrameSelectionReason.GLOBAL_CHANGE


def test_min_selection_interval_measured_from_last_selected_frame() -> None:
    selector = _selector(FULL_CHANGE)
    selector.consider(MIN_SELECTION_INTERVAL_MS - 1, _gray(255))

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS, _gray(255))

    assert selection.reason is FrameSelectionReason.GLOBAL_CHANGE


def test_change_suppressed_when_every_frame_changes_faster_than_min_interval() -> None:
    selector = _selector(FULL_CHANGE)

    selected = [ts for ts in range(100, 10_001, 100) if selector.consider(ts, _gray(255)).selected]

    assert selected == list(range(1_000, 10_001, 1_000))


# --- Периодическое обновление и принудительное покрытие ------------------------------------------


def test_static_frame_not_selected_before_refresh_interval() -> None:
    selector = _selector()

    selection = selector.consider(REFRESH_INTERVAL_MS - 1, _gray(0))

    assert selection.selected is False


def test_periodic_selection_when_refresh_interval_elapsed_without_change() -> None:
    selector = _selector()

    selection = selector.consider(REFRESH_INTERVAL_MS, _gray(0))

    assert selection.reason is FrameSelectionReason.PERIODIC


def test_periodic_selections_follow_refresh_interval_from_last_selection() -> None:
    selector = _selector()

    selected = [ts for ts in range(1_000, 30_001, 1_000) if selector.consider(ts, _gray(0)).selected]

    assert selected == [10_000, 20_000, 30_000]


def test_coverage_selection_when_forced_and_no_change_detected() -> None:
    selector = _selector()

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS * 2, _gray(0), force_coverage=True)

    assert selection.reason is FrameSelectionReason.COVERAGE


def test_forced_coverage_does_not_override_detected_change() -> None:
    selector = _selector(FULL_CHANGE)

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS, _gray(255), force_coverage=True)

    assert selection.reason is FrameSelectionReason.GLOBAL_CHANGE


def test_forced_coverage_bypasses_min_selection_interval() -> None:
    # Фактическое поведение: CoverageBudget.needs_coverage выдаёт сигнал не чаще раза на окно,
    # поэтому анти-спам нарушается максимум на один кадр на границе окна покрытия.
    selector = _selector()

    selection = selector.consider(1, _gray(0), force_coverage=True)

    assert selection.reason is FrameSelectionReason.COVERAGE
    assert selector.selected_count == 2


# --- Приоритет причин ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("difference", "expected"),
    [
        pytest.param(
            FrameDifference(global_score=1.0, local_score=1.0, geometry_changed=True),
            FrameSelectionReason.GEOMETRY_CHANGE,
            id="geometry-over-global",
        ),
        pytest.param(
            FrameDifference(global_score=GLOBAL_THRESHOLD, local_score=1.0),
            FrameSelectionReason.GLOBAL_CHANGE,
            id="global-over-local",
        ),
        pytest.param(
            FrameDifference(global_score=GLOBAL_THRESHOLD / 2, local_score=LOCAL_THRESHOLD),
            FrameSelectionReason.LOCAL_CHANGE,
            id="local-over-periodic",
        ),
        pytest.param(
            FrameDifference(global_score=GLOBAL_THRESHOLD / 2, local_score=LOCAL_THRESHOLD / 2),
            FrameSelectionReason.PERIODIC,
            id="periodic-below-thresholds",
        ),
    ],
)
def test_reason_priority_when_several_reasons_apply(
    difference: FrameDifference,
    expected: FrameSelectionReason,
) -> None:
    selector = _selector(difference)

    selection = selector.consider(REFRESH_INTERVAL_MS, _gray(0), force_coverage=True)

    assert selection.reason is expected


# --- Якорь сравнения: медленный дрейф -----------------------------------------------------------


def test_slow_global_drift_selected_when_cumulative_change_crosses_threshold() -> None:
    selector = FrameSelector(_policy(refresh_interval_ms=300_000), pixel_mae)
    step = 5
    frames = [(index * MIN_SELECTION_INTERVAL_MS, _gray(index * step)) for index in range(13)]

    selections = [(ts, selector.consider(ts, signature)) for ts, signature in frames]

    selected = [(ts, selection.reason) for ts, selection in selections if selection.selected]
    assert selected == [
        (0, FrameSelectionReason.INITIAL),
        (6_000, FrameSelectionReason.GLOBAL_CHANGE),
        (12_000, FrameSelectionReason.GLOBAL_CHANGE),
    ]


def test_slow_local_drift_selected_when_cumulative_tile_change_crosses_threshold() -> None:
    selector = FrameSelector(_policy(refresh_interval_ms=300_000), pixel_mae)
    step = 20
    frames = []
    for index in range(9):
        pixels = np.zeros((32, 32, 3), dtype=np.uint8)
        pixels[:16, :16] = index * step
        frames.append((index * MIN_SELECTION_INTERVAL_MS, _signature(pixels)))

    selections = [(ts, selector.consider(ts, signature)) for ts, signature in frames]

    selected = [(ts, selection.reason) for ts, selection in selections if selection.selected]
    assert selected == [
        (0, FrameSelectionReason.INITIAL),
        (4_000, FrameSelectionReason.LOCAL_CHANGE),
        (8_000, FrameSelectionReason.LOCAL_CHANGE),
    ]


# --- Порядок тайм-кодов --------------------------------------------------------------------------


def test_duplicate_timestamp_skipped_without_selection() -> None:
    selector = _selector(FrameDifference(global_score=1.0, local_score=1.0, geometry_changed=True))

    selection = selector.consider(0, _gray(255), force_coverage=True)

    assert selection == FrameSelection()
    assert selector.selected_count == 1


def test_non_monotonic_timestamp_rejected() -> None:
    selector = _selector()
    selector.consider(2_000, _gray(0))

    with pytest.raises(ValueError, match="ordered"):
        selector.consider(1_999, _gray(0))


def test_negative_timestamp_rejected() -> None:
    selector = FrameSelector(_policy(), _FixedDifferenceDetector(NO_CHANGE))

    with pytest.raises(ValueError, match="timestamp"):
        selector.consider(-1, _gray(0))


# --- Лимит выбранных кадров ----------------------------------------------------------------------


def test_budget_exhausted_reported_when_selection_exceeds_max_frames() -> None:
    selector = _selector(FULL_CHANGE, max_selected_frames=2)
    selector.consider(MIN_SELECTION_INTERVAL_MS, _gray(255))

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS * 2, _gray(0))

    assert selection.budget_exhausted is True
    assert selection.selected is False
    assert selector.selected_count == 2


def test_budget_exhausted_not_reported_when_frame_has_no_selection_reason() -> None:
    selector = _selector(NO_CHANGE, max_selected_frames=1)

    selection = selector.consider(MIN_SELECTION_INTERVAL_MS, _gray(0))

    assert selection == FrameSelection()


# --- Валидация политики --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate_interval_ms", "min_selection_interval_ms", "refresh_interval_ms"),
    [
        pytest.param(2_000, 0, 1_000, id="refresh-below-candidate"),
        pytest.param(500, 5_000, 4_999, id="refresh-below-min-selection"),
    ],
)
def test_policy_rejected_when_refresh_shorter_than_sampling_intervals(
    candidate_interval_ms: int,
    min_selection_interval_ms: int,
    refresh_interval_ms: int,
) -> None:
    with pytest.raises(ValidationError, match="Refresh interval"):
        _policy(
            candidate_interval_ms=candidate_interval_ms,
            min_selection_interval_ms=min_selection_interval_ms,
            refresh_interval_ms=refresh_interval_ms,
        )


def test_policy_accepted_when_refresh_equals_longest_sampling_interval() -> None:
    policy = _policy(candidate_interval_ms=1_000, min_selection_interval_ms=5_000, refresh_interval_ms=5_000)

    assert policy.refresh_interval_ms == 5_000
