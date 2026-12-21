from .change_detection import FrameChangeDetector
from .dtos import FrameSelection, FrameSignature, SamplingPolicy
from .types import FrameSelectionReason


class FrameSelector:
    def __init__(self, policy: SamplingPolicy, change_detector: FrameChangeDetector) -> None:
        self._policy = policy
        self._change_detector = change_detector

        self._last_seen_ms: int | None = None

        self._anchor: FrameSignature | None = None
        self._anchor_ms: int | None = None

        self._selected_count = 0

    @property
    def selected_count(self) -> int:
        return self._selected_count

    def consider(
        self,
        timestamp_ms: int,
        signature: FrameSignature,
        *,
        force_coverage: bool = False,
    ) -> FrameSelection:
        if timestamp_ms < 0:
            raise ValueError("Invalid frame timestamp")

        if self._last_seen_ms is not None:
            if timestamp_ms < self._last_seen_ms:
                raise ValueError("Frames must be ordered by presentation time")

            if timestamp_ms == self._last_seen_ms:
                return FrameSelection()

        self._last_seen_ms = timestamp_ms

        if (reason := self._resolve_reason(timestamp_ms, signature)) is None and force_coverage:
            reason = FrameSelectionReason.COVERAGE

        if reason is None:
            return FrameSelection()

        if self._selected_count >= self._policy.max_selected_frames:
            return FrameSelection(budget_exhausted=True)

        self._anchor = signature
        self._anchor_ms = timestamp_ms
        self._selected_count += 1

        return FrameSelection(reason=reason)

    def _resolve_reason(self, timestamp_ms: int, signature: FrameSignature) -> FrameSelectionReason | None:
        if self._anchor is None or self._anchor_ms is None:
            return FrameSelectionReason.INITIAL

        elapsed = timestamp_ms - self._anchor_ms

        if elapsed < self._policy.min_selection_interval_ms:
            return None

        difference = self._change_detector.compare(self._anchor, signature, tile_size=self._policy.tile_size)

        if difference.geometry_changed:
            return FrameSelectionReason.GEOMETRY_CHANGE

        if difference.global_score >= self._policy.global_change_threshold:
            return FrameSelectionReason.GLOBAL_CHANGE

        if difference.local_score >= self._policy.local_change_threshold:
            return FrameSelectionReason.LOCAL_CHANGE

        if elapsed >= self._policy.refresh_interval_ms:
            return FrameSelectionReason.PERIODIC

        return None
