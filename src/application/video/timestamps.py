from fractions import Fraction

from .exceptions import InvalidVideoTimestampError


def normalize_timestamp_ms(pts: int | None, time_base: Fraction | None, *, origin_us: int) -> int:
    """Presentation timestamp относительно начала записи."""

    if pts is None or time_base is None:
        raise InvalidVideoTimestampError("Frame presentation timestamp is missing")

    if time_base <= 0:
        raise InvalidVideoTimestampError("Invalid frame time base")

    numerator = pts * time_base.numerator * 1_000_000 - origin_us * time_base.denominator
    denominator = time_base.denominator * 1000

    return numerator // denominator
