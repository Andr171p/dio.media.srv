import asyncio
import contextlib
from asyncio.subprocess import PIPE

from .exceptions import FFmpegError


async def run_process(*args: str, timeout: float = 600) -> tuple[bytes, bytes]:
    process = await asyncio.create_subprocess_exec(*args, stdout=PIPE, stderr=PIPE)

    try:
        async with asyncio.timeout(timeout):
            stdout, stderr = await process.communicate()

    except (TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()

        await process.communicate()
        raise

    if process.returncode != 0:
        raise FFmpegError(stderr.decode(errors="replace")[-4000:])

    return stdout, stderr
