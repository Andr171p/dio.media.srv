import asyncio
import importlib
import signal
import sys
from collections.abc import Sequence

from temporalio.worker import Worker

from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig

_WORKER_ENTRYPOINTS: dict[str, tuple[str, str]] = {
    "core": (".core", "run_core_worker"),
    "storage": (".storage", "run_storage_worker"),
    "security": (".security", "run_security_worker"),
    "media": (".media", "run_media_workers"),
    "processing": (".processing", "run_processing_worker"),
    "transcription": (".transcription", "run_transcription_worker"),
    "ocr-local": (".ocr", "run_ocr_local_worker"),
    "ocr-cloud": (".ocr", "run_ocr_cloud_worker"),
    "vision": (".vision", "run_vision_worker"),
    "video": (".video", "run_video_worker"),
}

WORKER_NAMES: Sequence[str] = tuple(_WORKER_ENTRYPOINTS)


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
    if (entry := _WORKER_ENTRYPOINTS.get(name)) is None:
        known = ", ".join(WORKER_NAMES)
        raise ValueError(f"Unknown worker: {name!r}. Expected one of: {known}.")

    module_name, fn_name = entry
    module = importlib.import_module(module_name, package=__package__)
    runner = getattr(module, fn_name)

    client = await connect(TemporalConfig())
    await runner(client)


__all__ = ["WORKER_NAMES", "run_worker", "serve_workers"]
