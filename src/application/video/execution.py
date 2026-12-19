"""Асинхронное выполнение подготовки."""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event


async def run_video_preparation[T](
    work: Callable[[Callable[[], bool]], T],
    *,
    executor: ThreadPoolExecutor,
    semaphore: asyncio.Semaphore,
) -> T:
    async with semaphore:
        stop = Event()

        loop = asyncio.get_running_loop()
        context = copy_context()

        future = loop.run_in_executor(executor, context.run, work, stop.is_set)

        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            stop.set()

            while not future.done():
                # noinspection PyBroadException
                try:
                    await asyncio.shield(future)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break

            if future.done() and not future.cancelled():
                future.exception()

            raise
