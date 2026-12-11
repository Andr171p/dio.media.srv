import asyncio
import contextlib
import os
from collections.abc import Sequence
from pathlib import Path
from subprocess import PIPE

from .exceptions import FFmpegError


def ms_to_seconds(ms: int) -> str:
    """Форматирует миллисекунды для ffmpeg CLI."""
    return f"{ms / 1000:.3f}"


async def run_process(cmd: Sequence[str], *, timeout: float = 600) -> tuple[bytes, bytes]:
    process = await asyncio.create_subprocess_exec(*cmd, stdout=PIPE, stderr=PIPE)

    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate()
    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()

            with contextlib.suppress(Exception):
                await process.communicate()

        raise

    if process.returncode != 0:
        raise FFmpegError(stderr.decode(errors="replace")[-4000:])

    return stdout, stderr


async def run_process_to_file(cmd: Sequence[str], target: Path, *, timeout: float = 600) -> None:
    """Запускает процесс с записью в ``target`` через временный файл и ``os.replace``."""

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.stem}.{os.getpid()}.tmp{target.suffix}")

    try:
        await run_process([*cmd, str(tmp)], timeout=timeout)
        os.replace(tmp, target)

    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)

        raise
