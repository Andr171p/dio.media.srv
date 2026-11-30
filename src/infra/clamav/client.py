import asyncio
import struct
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from src.application.security.exceptions import (
    ScannerLimitExceededError,
    ScannerProtocolError,
    ScannerUnavailableError,
)
from src.application.security.scanner import ScanResult
from src.domain.assets.security import SecurityVerdict

from .config import ClamAvConfig

_FRAME_HEADER = struct.Struct("!I")
_END_OF_STREAM = _FRAME_HEADER.pack(0)


async def _read_response(reader: asyncio.StreamReader) -> str:
    response = await reader.readuntil(b"\0")
    return response[:-1].decode("utf-8", errors="replace")


def _parse_signature_database_at(version: str) -> datetime | None:
    """Извлекает timestamp базы сигнатур из ответа ``VERSION``.

    Формат: ``ClamAV <ver>/<db_ver>/<date>``.
    """

    _version, _separator, database_at = version.partition("/")
    _database_version, _separator, database_date = database_at.partition("/")
    if not database_date:
        return None

    try:
        parsed = parsedate_to_datetime(database_date)
    except (TypeError, ValueError, IndexError):
        return None

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)

    return parsed.astimezone(UTC)


def _parse_response(response: str, *, version: str, scanned_bytes: int) -> ScanResult:
    signature_database_at = _parse_signature_database_at(version)

    if response == "stream: OK":
        return ScanResult(
            verdict=SecurityVerdict.CLEAN,
            scanner="clamav",
            scanner_version=version,
            signature_database_at=signature_database_at,
            scanned_bytes=scanned_bytes,
        )

    if response.startswith("stream: ") and response.endswith(" FOUND"):
        signature = response.removeprefix("stream: ").removesuffix(" FOUND")

        verdict = (
            SecurityVerdict.UNSCANNABLE
            if signature.startswith(("Heuristics.Limits.Exceeded", "Heuristics.Encrypted"))
            else SecurityVerdict.INFECTED
        )

        return ScanResult(
            verdict=verdict,
            scanner="clamav",
            scanner_version=version,
            signature_database_at=signature_database_at,
            scanned_bytes=scanned_bytes,
            signature=signature,
        )

    if "INSTREAM size limit exceeded" in response:
        raise ScannerLimitExceededError("ClamAV stream size limit exceeded.")

    raise ScannerProtocolError("Unexpected or unsuccessful ClamAV scan response.")


class ClamAvClient:
    def __init__(self, config: ClamAvConfig) -> None:
        self._config = config

    async def scan(self, stream: AsyncIterator[bytes], *, size_bytes: int) -> ScanResult:
        if not 0 <= size_bytes <= self._config.max_file_size:
            raise ScannerLimitExceededError("File exceeds configured scanner size limit.")

        try:
            async with asyncio.timeout(self._config.scan_timeout) as scan_timer:
                version = await self.version()
                response, scanned_bytes = await self._scan_stream(stream, expected_size=size_bytes)
        except TimeoutError as exc:
            if scan_timer.expired():
                raise ScannerUnavailableError("ClamAV scan timed out.") from exc

            raise ScannerUnavailableError("ClamAV connection timed out.") from exc
        except (OSError, asyncio.IncompleteReadError) as exc:
            raise ScannerUnavailableError("ClamAV scan could not be completed.") from exc

        except asyncio.LimitOverrunError as exc:
            raise ScannerProtocolError("ClamAV response exceeds allowed size.") from exc

        return _parse_response(response, version=version, scanned_bytes=scanned_bytes)

    @asynccontextmanager
    async def _open_stream(self) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
        async with asyncio.timeout(self._config.connect_timeout):
            reader, writer = await asyncio.open_connection(
                self._config.host,
                self._config.port,
                limit=self._config.response_limit,
            )

        try:
            yield reader, writer
        finally:
            writer.close()
            with suppress(OSError, TimeoutError):
                async with asyncio.timeout(2):
                    await writer.wait_closed()

    async def _scan_stream(self, stream: AsyncIterator[bytes], *, expected_size: int) -> tuple[str, int]:
        async with self._open_stream() as (reader, writer):
            writer.write(b"zINSTREAM\0")
            await writer.drain()

            transferred = 0

            async for chunk in stream:
                if not chunk:
                    continue

                transferred += len(chunk)

                if transferred > expected_size:
                    raise ScannerProtocolError("Content exceeds expected size.")

                view = memoryview(chunk)

                for offset in range(0, len(view), self._config.chunk_size):
                    part = view[offset : offset + self._config.chunk_size]

                    writer.write(_FRAME_HEADER.pack(len(part)))
                    writer.write(part)

                    # TCP backpressure
                    await writer.drain()

            if transferred != expected_size:
                raise ScannerProtocolError("Incomplete content stream.")

            writer.write(_END_OF_STREAM)
            await writer.drain()

            return await _read_response(reader), transferred

    async def _command(self, command: bytes) -> str:
        async with self._open_stream() as (reader, writer):
            async with asyncio.timeout(self._config.connect_timeout):
                writer.write(command)
                await writer.drain()

                return await _read_response(reader)

    async def ping(self) -> bool:
        return await self._command(b"zPING\0") == "PONG"

    async def version(self) -> str:
        response = await self._command(b"zVERSION\0")

        if not response.startswith("ClamAV "):
            raise ScannerProtocolError("Unexpected ClamAV version response.")

        return response
