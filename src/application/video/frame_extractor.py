from typing import Literal, Protocol

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from src.application.images.dtos import PreparedImage


@dataclass(frozen=True, slots=True)
class DecodedVideoFrame:
    """Один запрошенный кадр после hold-last выбора."""

    requested_ms: int
    actual_ms: int
    image: PreparedImage


class VideoFrameExtractor(Protocol):
    def extract_frames(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        timestamps_ms: tuple[int, ...],
        max_side: int,
        image_format: Literal["png", "jpeg"],
        jpeg_quality: int = 90,
        jpeg_subsample: Literal["444"] = "444",
        cancelled: Callable[[], bool] | None = None,
    ) -> AbstractContextManager[Iterator[DecodedVideoFrame]]: ...
