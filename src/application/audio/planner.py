from bisect import bisect_left, bisect_right
from collections.abc import Sequence

from src.application.audio.config import AudioChunkingConfig
from src.application.audio.dtos import AudioChunk


def plan_audio_chunks(
    *,
    duration_ms: int,
    boundaries: Sequence[int],
    config: AudioChunkingConfig,
) -> tuple[AudioChunk, ...]:
    """Выполняет план разбиения на аудио чанки."""

    if duration_ms < 0:
        raise ValueError("duration_ms must be >= 0")

    boundaries = tuple(sorted({boundary for boundary in boundaries if 0 < boundary < duration_ms}))

    chunks: list[AudioChunk] = []
    start = 0

    while start < duration_ms:
        end = _select_boundary(start_ms=start, duration_ms=duration_ms, boundaries=boundaries, config=config)

        start_ms = max(0, start - config.overlap_ms)
        end_ms = min(duration_ms, end + config.overlap_ms)

        chunks.append(
            AudioChunk(
                index=len(chunks),
                start_ms=start_ms,
                end_ms=end_ms,
                accepted_start_ms=start,
                accepted_end_ms=end,
            )
        )

        start = end

    return tuple(chunks)


def _select_boundary(
    *,
    start_ms: int,
    duration_ms: int,
    boundaries: Sequence[int],
    config: AudioChunkingConfig,
) -> int:
    """Выбирает конец следующего логического чанка.

    В первую очередь функция ищет безопасную границу около целевой
    длительности чанка. Поиск ограничивается:

    - минимальной длительностью чанка;
    - окном ``boundary_search_ms`` вокруг целевой точки;
    - максимальной длительностью чанка;
    - полной длительностью аудио.

    Из подходящих границ выбирается ближайшая к целевой точке.

    Граница, после которой остаётся ненулевой фрагмент короче
    ``min_duration_ms``, игнорируется, чтобы не создавать слишком
    маленький последний чанк.

    Если безопасной границы нет, выполняется принудительное разбиение.
    При этом конечная точка по возможности сдвигается назад так, чтобы
    оставшийся последний фрагмент имел хотя бы ``min_duration_ms``.

    Args:
        start_ms: Начало логического чанка в абсолютных миллисекундах.
        duration_ms: Полная длительность аудио.
        boundaries: Доступные безопасные точки разбиения.
        config: Настройки chunking.

    Returns:
        Абсолютную позицию конца чанка в миллисекундах.
    """

    remaining_ms = duration_ms - start_ms

    if remaining_ms <= config.max_duration_ms:
        return duration_ms

    lower = start_ms + config.min_duration_ms
    upper = start_ms + config.max_duration_ms

    # По возможности не создаём слишком короткий хвост.
    tail_safe_upper = duration_ms - config.min_duration_ms

    if tail_safe_upper >= lower:
        upper = min(upper, tail_safe_upper)

    target = min(max(start_ms + config.target_duration_ms, lower), upper)

    search_start = max(lower, target - config.boundary_search_ms)
    search_end = min(upper, target + config.boundary_search_ms)

    left = bisect_left(boundaries, search_start)
    right = bisect_right(boundaries, search_end)

    return min(
        boundaries[left:right],
        key=lambda boundary: (abs(boundary - target), boundary),
        default=target,
    )


__all__ = ["plan_audio_chunks"]
