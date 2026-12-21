from typing import Annotated, Protocol

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from typing_extensions import Doc

from src.application.images.dtos import PreparedImage

from .dtos import FrameSignature


@dataclass(frozen=True, slots=True)
class FrameCandidate:
    """Кадр-кандидат для последующего анализа.

    ``materialize`` доступен только до перехода итератора к следующему кадру.
    """

    timestamp_ms: int
    signature: FrameSignature
    materialize: Annotated[
        Callable[[], PreparedImage],
        Doc(
            "Позволяет закодировать полноценное изображение только тогда, "
            "когда selector принял решение о его использовании."
        ),
    ] = field(repr=False, compare=False)


class VideoDecoder(Protocol):
    def candidates(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        start_ms: int,
        end_ms: int | None,
        interval_ms: int,
        thumbnail_side: int,
        cancelled: Callable[[], bool] | None = None,
    ) -> AbstractContextManager[Iterator[FrameCandidate]]: ...


__all__ = ["FrameCandidate", "VideoDecoder"]
