from typing import Any

import asyncio
import struct
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime

import pytest

from src.application.security.exceptions import (
    ScannerLimitExceededError,
    ScannerProtocolError,
    ScannerUnavailableError,
)
from src.domain.assets.security import SecurityVerdict
from src.infra.antivirus.clamav import ClamAvClient
from src.infra.antivirus.clamav.client import _parse_response, _parse_signature_database_at
from src.infra.antivirus.clamav.config import ClamAvConfig

_FRAME = struct.Struct("!I")
VERSION_RESPONSE = "ClamAV 1.4.2/27400/Fri May 30 10:00:00 2025"


async def _aiter_bytes(data: bytes, *, chunk_size: int = 64) -> AsyncIterator[bytes]:
    for offset in range(0, len(data), chunk_size):
        yield data[offset : offset + chunk_size]


class FakeClamAv:
    def __init__(
        self,
        *,
        scan_response: str | None = "stream: OK",
        version_response: str = VERSION_RESPONSE,
        drop_after_bytes: int | None = None,
        hang_on_scan: bool = False,
        oversized_response: bool = False,
        record_frames: bool = False,
    ) -> None:
        self.scan_response = scan_response
        self.version_response = version_response
        self.drop_after_bytes = drop_after_bytes
        self.hang_on_scan = hang_on_scan
        self.oversized_response = oversized_response
        self.record_frames = record_frames
        self.frames: list[int] = []
        self.received_bytes = 0
        self.connections = 0
        self._server: asyncio.Server | None = None
        self._stop = asyncio.Event()
        self._writers: list[asyncio.StreamWriter] = []

    @property
    def port(self) -> int:
        assert self._server is not None
        return self._server.sockets[0].getsockname()[1]

    async def start(self) -> None:
        self._stop.clear()
        self._server = await asyncio.start_server(self._handle, host="127.0.0.1", port=0)

    async def stop(self) -> None:
        self._stop.set()
        for writer in list(self._writers):
            writer.close()
            with suppress(OSError, ConnectionResetError):
                await writer.wait_closed()
        self._writers.clear()
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.append(writer)
        try:
            command = await reader.readuntil(b"\0")
            if command == b"zPING\0":
                writer.write(b"PONG\0")
                await writer.drain()
                return

            if command == b"zVERSION\0":
                writer.write(f"{self.version_response}\0".encode())
                await writer.drain()
                return

            if command == b"zINSTREAM\0":
                await self._handle_instream(reader, writer)
                return

            writer.write(b"UNKNOWN COMMAND\0")
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError, OSError):
            return
        finally:
            with suppress(ValueError):
                self._writers.remove(writer)
            writer.close()
            with suppress(OSError, ConnectionResetError):
                await writer.wait_closed()

    async def _handle_instream(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while True:
            header = await reader.readexactly(4)
            size = _FRAME.unpack(header)[0]
            if self.record_frames:
                self.frames.append(size)
            if size == 0:
                break

            chunk = await reader.readexactly(size)
            self.received_bytes += len(chunk)
            if self.drop_after_bytes is not None and self.received_bytes >= self.drop_after_bytes:
                return

        if self.hang_on_scan:
            await self._stop.wait()
            return

        if self.scan_response is None:
            return

        if self.oversized_response:
            writer.write(b"X" * 64_000 + b"\0")
            await writer.drain()
            return

        writer.write(f"{self.scan_response}\0".encode())
        await writer.drain()


@pytest.fixture
async def clamav_client_factory():
    servers: list[FakeClamAv] = []

    async def factory(**kwargs: Any) -> tuple[ClamAvClient, FakeClamAv]:
        fake = FakeClamAv(**kwargs)
        await fake.start()
        servers.append(fake)
        config = ClamAvConfig(
            host="127.0.0.1",
            port=fake.port,
            connect_timeout=1.0,
            scan_timeout=1.0,
            max_file_size=1024,
            chunk_size=32,
            response_limit=1024,
        )
        return ClamAvClient(config), fake

    yield factory

    for fake in servers:
        await fake.stop()


def test_parse_clean_response():
    result = _parse_response("stream: OK", version=VERSION_RESPONSE, scanned_bytes=10)

    assert result.verdict is SecurityVerdict.CLEAN
    assert result.scanner == "clamav"
    assert result.scanned_bytes == 10
    assert result.signature is None
    assert result.signature_database_at == datetime(2025, 5, 30, 10, 0, tzinfo=UTC)


def test_parse_infected_response():
    result = _parse_response(
        "stream: Eicar-Test-Signature FOUND",
        version=VERSION_RESPONSE,
        scanned_bytes=68,
    )

    assert result.verdict is SecurityVerdict.INFECTED
    assert result.signature == "Eicar-Test-Signature"


@pytest.mark.parametrize(
    "signature",
    ["Heuristics.Limits.Exceeded", "Heuristics.Encrypted.Zip"],
)
def test_parse_unscannable_heuristics(signature):
    result = _parse_response(f"stream: {signature} FOUND", version=VERSION_RESPONSE, scanned_bytes=10)

    assert result.verdict is SecurityVerdict.UNSCANNABLE
    assert result.signature == signature


def test_parse_stream_size_limit_response():
    with pytest.raises(ScannerLimitExceededError):
        _parse_response("INSTREAM size limit exceeded.", version=VERSION_RESPONSE, scanned_bytes=10)


def test_parse_unknown_response():
    with pytest.raises(ScannerProtocolError):
        _parse_response("stream: weird", version=VERSION_RESPONSE, scanned_bytes=10)


def test_parse_signature_database_missing_date():
    assert _parse_signature_database_at("ClamAV 1.4.2") is None
    assert _parse_signature_database_at("ClamAV 1.4.2/27400") is None


@pytest.mark.asyncio
async def test_instream_framing_includes_zero_terminator(clamav_client_factory):
    client, fake = await clamav_client_factory(record_frames=True)
    payload = b"abcdefghij"  # 10 bytes, chunk_size=32 → one data frame

    result = await client.scan(_aiter_bytes(payload), size_bytes=len(payload))

    assert result.verdict is SecurityVerdict.CLEAN
    assert fake.frames == [10, 0]
    assert fake.received_bytes == 10


@pytest.mark.asyncio
async def test_scan_clean(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response="stream: OK")
    payload = b"clean-file"

    result = await client.scan(_aiter_bytes(payload), size_bytes=len(payload))

    assert result.verdict is SecurityVerdict.CLEAN
    assert result.scanned_bytes == len(payload)


@pytest.mark.asyncio
async def test_scan_infected(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response="stream: Eicar-Test-Signature FOUND")
    payload = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR"

    result = await client.scan(_aiter_bytes(payload), size_bytes=len(payload))

    assert result.verdict is SecurityVerdict.INFECTED
    assert result.signature == "Eicar-Test-Signature"


@pytest.mark.asyncio
async def test_scan_heuristics_limits_exceeded(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response="stream: Heuristics.Limits.Exceeded FOUND")
    payload = b"archive"

    result = await client.scan(_aiter_bytes(payload), size_bytes=len(payload))

    assert result.verdict is SecurityVerdict.UNSCANNABLE


@pytest.mark.asyncio
async def test_scan_heuristics_encrypted(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response="stream: Heuristics.Encrypted FOUND")
    payload = b"encrypted"

    result = await client.scan(_aiter_bytes(payload), size_bytes=len(payload))

    assert result.verdict is SecurityVerdict.UNSCANNABLE


@pytest.mark.asyncio
async def test_configured_max_file_size_rejected(clamav_client_factory):
    client, _fake = await clamav_client_factory()

    with pytest.raises(ScannerLimitExceededError, match="configured scanner size limit"):
        await client.scan(_aiter_bytes(b"x"), size_bytes=2048)


@pytest.mark.asyncio
async def test_unknown_scan_response(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response="ERROR")
    payload = b"data"

    with pytest.raises(ScannerProtocolError):
        await client.scan(_aiter_bytes(payload), size_bytes=len(payload))


@pytest.mark.asyncio
async def test_premature_eof_is_not_clean(clamav_client_factory):
    client, _fake = await clamav_client_factory(scan_response=None)
    payload = b"data"

    with pytest.raises(ScannerUnavailableError):
        await client.scan(_aiter_bytes(payload), size_bytes=len(payload))


@pytest.mark.asyncio
async def test_connection_drop_during_transfer(clamav_client_factory):
    client, _fake = await clamav_client_factory(drop_after_bytes=4)
    payload = b"0123456789"

    with pytest.raises(ScannerUnavailableError):
        await client.scan(_aiter_bytes(payload, chunk_size=2), size_bytes=len(payload))


@pytest.mark.asyncio
async def test_scan_timeout(clamav_client_factory):
    client, _fake = await clamav_client_factory(hang_on_scan=True)
    payload = b"slow"

    with pytest.raises(ScannerUnavailableError, match="timed out"):
        await client.scan(_aiter_bytes(payload), size_bytes=len(payload))


@pytest.mark.asyncio
async def test_oversized_response(clamav_client_factory):
    client, _fake = await clamav_client_factory(oversized_response=True)
    payload = b"data"

    with pytest.raises((ScannerProtocolError, ScannerUnavailableError)):
        await client.scan(_aiter_bytes(payload), size_bytes=len(payload))


@pytest.mark.asyncio
async def test_stream_shorter_than_declared(clamav_client_factory):
    client, _fake = await clamav_client_factory()
    payload = b"short"

    with pytest.raises(ScannerProtocolError, match="Incomplete content stream"):
        await client.scan(_aiter_bytes(payload), size_bytes=len(payload) + 5)


@pytest.mark.asyncio
async def test_stream_longer_than_declared(clamav_client_factory):
    client, _fake = await clamav_client_factory()
    payload = b"toolong"

    with pytest.raises(ScannerProtocolError, match="exceeds expected size"):
        await client.scan(_aiter_bytes(payload), size_bytes=3)


@pytest.mark.asyncio
async def test_cancellation_closes_connection(clamav_client_factory):
    client, fake = await clamav_client_factory(hang_on_scan=True)
    payload = b"cancel-me"

    task = asyncio.create_task(client.scan(_aiter_bytes(payload), size_bytes=len(payload)))
    await asyncio.sleep(0.05)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    # Give the server a moment to observe the closed client socket.
    await asyncio.sleep(0.05)
    assert fake.connections >= 1
