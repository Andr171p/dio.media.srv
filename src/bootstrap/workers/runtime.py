import asyncio
import signal

from temporalio.worker import Worker

from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig


async def serve_worker(worker: Worker) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    signals = signal.SIGINT, signal.SIGTERM

    for sig in signals:
        loop.add_signal_handler(sig, stop.set)

    # noinspection PyUnreachableCode
    try:
        async with worker:
            await stop.wait()
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)


async def run_worker(name: str) -> None:
    temporal_config = TemporalConfig()
    client = connect(temporal_config)

    match name:
        case "processing":
            from .processing import run_processing_worker

            await run_processing_worker(client)

        case "transcription":
            from .transcription import run_transcription_worker

            await run_transcription_worker(client)

    raise ValueError(f"Unknown worker: {name}")


__all__ = ["run_worker", "serve_worker"]
