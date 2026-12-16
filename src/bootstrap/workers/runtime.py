import asyncio
import signal
import sys
from collections.abc import Sequence

from temporalio.worker import Worker

from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig

WORKER_NAMES: Sequence[str] = (
    "core",
    "storage",
    "security",
    "media",
    "processing",
    "transcription",
    "ocr-local",
    "ocr-cloud",
    "vision",
)


async def serve_workers(*workers: Worker) -> None:
    if not workers:
        raise ValueError("At least one worker is required.")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    signals = (signal.SIGINT, signal.SIGTERM)
    registered: list[signal.Signals] = []

    def _request_stop(*_args: object) -> None:
        stop.set()

    if sys.platform == "win32":
        for sig in signals:
            signal.signal(sig, _request_stop)
    else:
        for sig in signals:
            loop.add_signal_handler(sig, stop.set)
            registered.append(sig)

    # noinspection PyUnreachableCode
    try:
        async with asyncio.TaskGroup() as group:
            for worker in workers:
                group.create_task(_run_until_stopped(worker, stop))
    finally:
        if sys.platform == "win32":
            for sig in signals:
                signal.signal(sig, signal.SIG_DFL)
        else:
            for sig in registered:
                loop.remove_signal_handler(sig)


async def _run_until_stopped(worker: Worker, stop: asyncio.Event) -> None:
    async with worker:
        await stop.wait()


async def run_worker(name: str) -> None:
    client = await connect(TemporalConfig())

    # noinspection PyUnreachableCode
    match name:
        case "core":
            from .core import run_core_worker

            await run_core_worker(client)

        case "storage":
            from .storage import run_storage_worker

            await run_storage_worker(client)

        case "security":
            from .security import run_security_worker

            await run_security_worker(client)

        case "media":
            from .media import run_media_workers

            await run_media_workers(client)

        case "processing":
            from .processing import run_processing_worker

            await run_processing_worker(client)

        case "transcription":
            from .transcription import run_transcription_worker

            await run_transcription_worker(client)

        case "ocr-local":
            from .ocr import run_ocr_local_worker

            await run_ocr_local_worker(client)

        case "ocr-cloud":
            from .ocr import run_ocr_cloud_worker

            await run_ocr_cloud_worker(client)

        case "vision":
            from .vision import run_vision_worker

            await run_vision_worker(client)

        case _:
            known = ", ".join(WORKER_NAMES)
            raise ValueError(f"Unknown worker: {name!r}. Expected one of: {known}.")


__all__ = ["WORKER_NAMES", "run_worker", "serve_workers"]
