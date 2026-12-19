"""Подготовка кадров, объединяет декодер, селектор и управление бюджетом."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .coverage_budget import CoverageBudget
from .decoder import FrameCandidate, VideoDecoder
from .dtos import SamplingPolicy
from .exceptions import VideoDecodingCancelledError, VideoLimitExceededError

# Либо возвращает причины выбора и обновляет anchor селектора, либо отклоняет кадр.
type CandidatesSelector = Callable[[FrameCandidate, bool], str | None]


@dataclass(frozen=True, slots=True)
class LocalPreparedFrame:
    index: int
    timestamp_ms: int

    path: Path
    sha256: str

    width: int
    height: int

    reason: str


@dataclass(frozen=True, slots=True)
class LocalPreparedFrames:
    frames: tuple[LocalPreparedFrame, ...]

    candidates_count: int
    budget_blocked_candidates: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class VideoSlice:
    stream_index: int
    origin_us: int
    start_ms: int
    end_ms: int


def prepare_frames(
    source: Path,
    directory: Path,
    *,
    video_slice: VideoSlice,
    policy: SamplingPolicy,
    decoder: VideoDecoder,
    selector: CandidatesSelector,
    max_total_bytes: int,
    coverage_window_ms: int = 30_000,
    cancelled: Callable[[], bool] | None = None,
) -> LocalPreparedFrames:
    """Pipeline подготовки кадров, не материализует изображение до тех пор,
    пока не уверены, что кадр действительно нужен.

    - основное декодирование происходит последовательно;
    - сравнения выполняются на небольших RGB thumbnails;
    - PNG создаётся только для выбранных кадров;
    - SHA-256 вычисляется только для подготовленных изображений;
    - полные изображения не накапливаются в оперативной памяти;
    - подготовленные файлы лежат в ограниченном локальном workspace.
    """

    if max_total_bytes <= 0:
        raise ValueError("Invalid workspace limit")

    budget = CoverageBudget(
        start_ms=video_slice.start_ms,
        end_ms=video_slice.end_ms,
        max_frames=policy.max_selected_frames,
        window_ms=coverage_window_ms,
    )

    frames: list[LocalPreparedFrame] = []

    candidates_count, blocked, total_bytes = 0, 0, 0

    def _check_cancelled() -> None:
        if cancelled is not None and cancelled():
            raise VideoDecodingCancelledError("Video preparation cancelled")

    _check_cancelled()

    with decoder.candidates(
        source,
        stream_index=video_slice.stream_index,
        origin_us=video_slice.origin_us,
        start_ms=video_slice.start_ms,
        end_ms=video_slice.end_ms,
        interval_ms=policy.candidate_interval_ms,
        thumbnail_side=policy.thumbnail_side,
        cancelled=cancelled,
    ) as candidates:
        for candidate in candidates:
            _check_cancelled()

            candidates_count += 1
            timestamp = candidate.timestamp_ms

            if not budget.can_select(timestamp):
                blocked += 1
                continue

            if (reason := selector(candidate, budget.needs_coverage(timestamp))) is None:
                continue

            image = candidate.materialize()
            _check_cancelled()

            if image.mime_type != "image/png":
                raise ValueError("Expected a PNG from the decoder")

            if total_bytes + len(image.content) > max_total_bytes:
                raise VideoLimitExceededError("Prepared frames exceed workspace limit")

            index = len(frames)
            path = directory / f"{index:08d}.png"
            digest = hashlib.sha256(image.content).hexdigest()

            with path.open("xb") as file:
                file.write(image.content)

            frames.append(
                LocalPreparedFrame(
                    index=index,
                    timestamp_ms=timestamp,
                    path=path,
                    sha256=digest,
                    width=image.width,
                    height=image.height,
                    reason=reason,
                ),
            )

            total_bytes += len(image.content)
            budget.record_selection(timestamp)

            del image

    return LocalPreparedFrames(
        frames=tuple(frames),
        candidates_count=candidates_count,
        budget_blocked_candidates=blocked,
        total_bytes=total_bytes,
    )
