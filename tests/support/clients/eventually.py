from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable


async def eventually[T](
    read: Callable[[], Awaitable[T]],
    predicate: Callable[[T], bool],
    *,
    timeout: float = 30,
    interval: float = 0.2,
) -> T:
    """Poll ``read`` until ``predicate`` holds or ``timeout`` elapses."""

    async with asyncio.timeout(timeout):
        while True:
            value = await read()
            if predicate(value):
                return value
            await asyncio.sleep(interval)


__all__ = ["eventually"]
