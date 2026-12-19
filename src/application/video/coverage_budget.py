"""Реализация алгоритма контролируемого равномерного сэмплирования - ``CoverageBudget``.

Алгоритм обеспечивает следующие свойства:
- не превышает общий бюджет;
- резервирует возможность анализа последующих временных интервалов;
- переносит неиспользованные слоты на следующие интервалы;
- не требует второго прохода декодирования;
- использует константное количество памяти;
- предлагает базовое наблюдение для каждого нового временного окна, содержащего кадры.
"""

from dataclasses import dataclass, field


@dataclass(slots=True)
class CoverageBudget:
    """Отвечает за контролирование равномерного сэмплирования (прореживания)
    кадров по временной шкале видео, который гарантирует, что при потоковом проходе по ролику
    от начала до конца лимит ``max_frames`` не исчерпается слишком рано,
    а кадры распределятся по всей длительности.

    Без такого контроллера бюджета жадный отбор (например, детектор смены сцен или движения)
    может забрать все ``max_frames`` в первые же 10 секунд экшена
    и оставить остаток видео вообще без кадров.
    """

    start_ms: int
    end_ms: int
    max_frames: int
    window_ms: int = 30_000

    _windows: int = field(init=False, repr=False)
    _selected: int = field(default=0, init=False, repr=False)
    _last_window: int = field(default=-1, init=False, repr=False)
    _last_timestamp_ms: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError("Invalid coverage range")

        if self.max_frames <= 0 or self.window_ms <= 0:
            raise ValueError("Invalid coverage budget")

        duration = self.end_ms - self.start_ms

        self._windows = min(self.max_frames, (duration + self.window_ms - 1) // self.window_ms)

    def _window(self, timestamp_ms: int) -> int:
        """Перевод тайм-кода в номер окна.

        1. Проверяет что кадр попадает в полуинтервал ``[start_ms; end_ms)``.
        2. Линейно масштабирует позицию кадра на отрезке в индекс окна от 0 до ``_windows`` - 1
        """

        if not self.start_ms <= timestamp_ms < self.end_ms:
            raise ValueError("Timestamp outside coverage range")

        return (timestamp_ms - self.start_ms) * self._windows // (self.end_ms - self.start_ms)

    def can_select(self, timestamp_ms: int) -> bool:
        """Проверяет, укладывается ли кадр в бюджет."""

        window = self._window(timestamp_ms)

        if self._last_timestamp_ms is not None and timestamp_ms <= self._last_timestamp_ms:
            return False

        available = (window + 1) * self.max_frames // self._windows

        return self._selected < available

    def needs_coverage(self, timestamp_ms) -> bool:
        """Сигнал о пустом окне (принудительное покрытие)."""
        return self.can_select(timestamp_ms) and self._window(timestamp_ms) > self._last_window

    def record_selection(self, timestamp_ms: int) -> None:
        """Фиксация выбора кадра, вызывается после того, как внешний код решил оставить кадр."""

        if not self.can_select(timestamp_ms):
            raise ValueError("Selection violates coverage budget")

        self._selected += 1
        self._last_window = self._window(timestamp_ms)
        self._last_timestamp_ms = timestamp_ms

    @property
    def selected(self) -> int:
        return self._selected


__all__ = ["CoverageBudget"]
