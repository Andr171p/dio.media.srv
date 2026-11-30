import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from temporalio import activity


@asynccontextmanager
async def heartbeat_every(interval: float = 10.0) -> AsyncIterator[None]:
    async def heartbeat_loop() -> None:
        while True:
            activity.heartbeat()
            await asyncio.sleep(interval)

    activity.heartbeat()
    task = asyncio.create_task(heartbeat_loop(), name="activity-heartbeat")

    try:
        yield
    finally:
        task.cancel()

        with suppress(asyncio.CancelledError):
            await task


__all__ = ["heartbeat_every"]
