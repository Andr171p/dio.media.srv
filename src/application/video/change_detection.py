from typing import Protocol

from .dtos import FrameDifference, FrameSignature


class FrameChangeDetector(Protocol):
    def compare(self, previous: FrameSignature, current: FrameSignature, *, tile_size: int) -> FrameDifference: ...
