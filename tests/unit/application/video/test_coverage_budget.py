"""Гарантии равномерного распределения бюджета кадров ``CoverageBudget`` по длительности видео.

Проверяется, что:
- жадный отбор (лавина смен сцен в начале ролика) не может исчерпать ``max_frames`` раньше времени
  и поздняя часть видео остаётся покрытой;
- неиспользованные слоты статичных участков переносятся на последующие окна;
- сигнал ``needs_coverage`` выдаётся ровно один раз на каждое новое окно без выбранных кадров;
- количество окон ограничено как длительностью, так и ``max_frames``;
- некорректные диапазоны, тайм-коды и превышение бюджета отклоняются.

Провал означает, что OCR/Vision анализируют только первые минуты ролика,
либо что лимит платных кадров превышается.
"""

from __future__ import annotations

from collections.abc import Iterable

import pytest

from src.application.video.coverage_budget import CoverageBudget

pytestmark = pytest.mark.unit


def _select_greedily(budget: CoverageBudget, timestamps: Iterable[int]) -> list[int]:
    selected = []
    for timestamp in timestamps:
        if budget.can_select(timestamp):
            budget.record_selection(timestamp)
            selected.append(timestamp)
    return selected


# --- Защита от жадного отбора --------------------------------------------------------------------


def test_greedy_burst_at_start_does_not_exhaust_budget_for_rest_of_video() -> None:
    duration_ms = 7_200_000
    budget = CoverageBudget(start_ms=0, end_ms=duration_ms, max_frames=120, window_ms=30_000)
    scene_change_burst = range(0, 30_000, 60)
    regular_candidates = range(30_000, duration_ms, 1_000)

    burst_selected = _select_greedily(budget, scene_change_burst)
    regular_selected = _select_greedily(budget, regular_candidates)

    window_ms = duration_ms // 120
    assert len(burst_selected) == 1
    assert budget.selected == 120
    assert regular_selected[-1] >= duration_ms - window_ms
    assert {ts // window_ms for ts in burst_selected + regular_selected} == set(range(120))


def test_unused_slots_carried_over_when_first_half_has_no_selections() -> None:
    duration_ms = 600_000
    budget = CoverageBudget(start_ms=0, end_ms=duration_ms, max_frames=40, window_ms=30_000)
    static_half = range(0, duration_ms // 2, 1_000)
    for timestamp in static_half:
        budget.can_select(timestamp)

    selected = _select_greedily(budget, range(duration_ms // 2, duration_ms, 1_000))

    assert budget.selected == 40
    assert len(selected) == 40
    assert min(selected) >= duration_ms // 2


def test_carried_over_slots_available_immediately_in_first_active_window() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=600_000, max_frames=40, window_ms=30_000)

    selected = _select_greedily(budget, range(300_000, 330_000, 1_000))

    assert len(selected) == 22


# --- Сигнал покрытия пустого окна ----------------------------------------------------------------


def test_needs_coverage_fires_once_per_window_when_selection_recorded() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=120_000, max_frames=8, window_ms=30_000)
    covered = []

    for timestamp in range(0, 120_000, 1_000):
        if budget.needs_coverage(timestamp):
            budget.record_selection(timestamp)
            covered.append(timestamp)

    assert covered == [0, 30_000, 60_000, 90_000]


def test_needs_coverage_stays_true_until_selection_recorded_in_window() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=120_000, max_frames=8, window_ms=30_000)
    budget.record_selection(0)

    signals = [budget.needs_coverage(timestamp) for timestamp in (30_000, 31_000, 32_000)]

    assert signals == [True, True, True]


def test_needs_coverage_false_when_window_already_has_selection() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=120_000, max_frames=8, window_ms=30_000)
    budget.record_selection(30_000)

    needs = budget.needs_coverage(31_000)

    assert needs is False
    assert budget.can_select(31_000) is True


def test_needs_coverage_fires_when_windows_skipped() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=120_000, max_frames=8, window_ms=30_000)
    budget.record_selection(0)

    needs = budget.needs_coverage(95_000)

    assert needs is True


# --- Количество окон -----------------------------------------------------------------------------


def test_short_range_split_into_ceil_duration_windows() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=45_000, max_frames=10, window_ms=30_000)

    selected = _select_greedily(budget, range(0, 45_000, 500))

    first_window = [ts for ts in selected if ts < 22_500]
    assert len(first_window) == 5
    assert len(selected) == 10


def test_windows_clamped_to_max_frames_when_range_has_more_windows() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=7_200_000, max_frames=10, window_ms=30_000)

    selected = _select_greedily(budget, range(0, 7_200_000, 1_000))

    assert selected == [window * 720_000 for window in range(10)]


def test_budget_respects_range_offset_when_start_not_zero() -> None:
    budget = CoverageBudget(start_ms=60_000, end_ms=120_000, max_frames=2, window_ms=30_000)

    selected = _select_greedily(budget, range(60_000, 120_000, 1_000))

    assert selected == [60_000, 90_000]


# --- Валидация -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start_ms", "end_ms"),
    [
        pytest.param(-1, 1_000, id="negative-start"),
        pytest.param(1_000, 1_000, id="empty-range"),
        pytest.param(2_000, 1_000, id="reversed-range"),
    ],
)
def test_invalid_range_rejected(start_ms: int, end_ms: int) -> None:
    with pytest.raises(ValueError, match="range"):
        CoverageBudget(start_ms=start_ms, end_ms=end_ms, max_frames=10)


@pytest.mark.parametrize(
    ("max_frames", "window_ms"),
    [
        pytest.param(0, 30_000, id="zero-frames"),
        pytest.param(-1, 30_000, id="negative-frames"),
        pytest.param(10, 0, id="zero-window"),
        pytest.param(10, -1, id="negative-window"),
    ],
)
def test_invalid_budget_rejected(max_frames: int, window_ms: int) -> None:
    with pytest.raises(ValueError, match="budget"):
        CoverageBudget(start_ms=0, end_ms=60_000, max_frames=max_frames, window_ms=window_ms)


@pytest.mark.parametrize("timestamp_ms", [999, 61_000, 70_000])
def test_timestamp_outside_range_rejected(timestamp_ms: int) -> None:
    budget = CoverageBudget(start_ms=1_000, end_ms=61_000, max_frames=10)

    with pytest.raises(ValueError, match="outside"):
        budget.can_select(timestamp_ms)


def test_record_selection_rejected_when_window_budget_exhausted() -> None:
    budget = CoverageBudget(start_ms=0, end_ms=60_000, max_frames=1)
    budget.record_selection(0)

    with pytest.raises(ValueError, match="budget"):
        budget.record_selection(1_000)

    assert budget.selected == 1


@pytest.mark.parametrize("timestamp_ms", [4_000, 5_000])
def test_cannot_select_when_timestamp_not_after_last_selection(timestamp_ms: int) -> None:
    budget = CoverageBudget(start_ms=0, end_ms=60_000, max_frames=10)
    budget.record_selection(5_000)

    can_select = budget.can_select(timestamp_ms)

    assert can_select is False
