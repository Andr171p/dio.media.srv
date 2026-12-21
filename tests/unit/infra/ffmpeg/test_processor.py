from typing import Any

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.application.audio.dtos import AudioChunk, AudioInfo
from src.infra.ffmpeg.audio_processor import FFmpegAudioProcessor, _parse_probe
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.exceptions import FFmpegError
from src.infra.ffmpeg.utils import ms_to_seconds

pytestmark = pytest.mark.unit


@pytest.fixture
def config() -> MediaToolsConfig:
    return MediaToolsConfig(
        ffmpeg={"path": "ffmpeg", "threads": 1},
        ffprobe={"path": "ffprobe"},
        command_timeout=30.0,
    )


@pytest.fixture
def processor(config: MediaToolsConfig) -> FFmpegAudioProcessor:
    return FFmpegAudioProcessor(config)


def test_ms_to_seconds_formats_milliseconds() -> None:
    assert ms_to_seconds(0) == "0.000"
    assert ms_to_seconds(1_500) == "1.500"
    assert ms_to_seconds(16) == "0.016"


def test_normalize_cmd_includes_channels_and_resample(processor: FFmpegAudioProcessor) -> None:
    command = processor._normalize_cmd(Path("source.mp3"), sample_rate=16_000, channels=1)

    assert command[:8] == [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-i",
        "source.mp3",
    ]
    assert command[command.index("-map") + 1] == "0:a:0"
    assert "-vn" in command
    assert command[command.index("-ac") + 1] == "1"
    assert command[command.index("-ar") + 1] == "16000"
    assert command[command.index("-c:a") + 1] == "pcm_s16le"
    assert command[command.index("-af") + 1] == "aresample=precision=28"
    assert command[command.index("-threads") + 1] == "1"
    assert str(command[-1]) != "source.mp3"  # output appended by run_process_to_file


def test_normalize_cmd_omits_ac_when_channels_none(processor: FFmpegAudioProcessor) -> None:
    command = processor._normalize_cmd(Path("source.wav"), sample_rate=8_000, channels=None)
    assert "-ac" not in command
    assert command[command.index("-ar") + 1] == "8000"


def test_extract_cmd_uses_atrim_bounds(processor: FFmpegAudioProcessor) -> None:
    chunk = AudioChunk(
        index=2,
        start_ms=1_000,
        end_ms=3_500,
        accepted_start_ms=1_200,
        accepted_end_ms=3_200,
    )
    command = processor._extract_cmd(Path("normalized.wav"), chunk)

    assert command[command.index("-af") + 1] == "atrim=start=1.000:end=3.500,asetpts=PTS-STARTPTS"
    assert command[command.index("-c:a") + 1] == "pcm_s16le"
    assert "accepted" not in " ".join(command)


def test_parse_probe_maps_stream_and_format(processor: FFmpegAudioProcessor) -> None:
    payload = {
        "streams": [
            {
                "codec_name": "pcm_s16le",
                "sample_rate": "16000",
                "channels": 1,
                "bit_rate": "256000",
            }
        ],
        "format": {"duration": "1.2345", "bit_rate": "256000"},
    }

    info = _parse_probe(json.dumps(payload).encode())

    assert info == AudioInfo(
        duration_ms=1234,
        sample_rate=16_000,
        channels=1,
        codec="pcm_s16le",
        bit_rate=256_000,
    )


def test_parse_probe_falls_back_to_format_bitrate(processor: FFmpegAudioProcessor) -> None:
    payload = {
        "streams": [{"codec_name": "aac", "sample_rate": "48000", "channels": 2}],
        "format": {"duration": "2.0", "bit_rate": "128000"},
    }

    info = _parse_probe(json.dumps(payload).encode())

    assert info.bit_rate == 128_000
    assert info.duration_ms == 2_000
    assert info.channels == 2


def test_parse_probe_requires_audio_stream(processor: FFmpegAudioProcessor) -> None:
    with pytest.raises(FFmpegError, match="no audio stream"):
        _parse_probe(b'{"streams":[],"format":{}}')


async def test_probe_invokes_ffprobe(
    processor: FFmpegAudioProcessor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "clip.wav"
    source.write_bytes(b"RIFF")

    payload = {
        "streams": [{"codec_name": "pcm_s16le", "sample_rate": "16000", "channels": 1}],
        "format": {"duration": "0.5"},
    }
    run = AsyncMock(return_value=(json.dumps(payload).encode(), b""))
    monkeypatch.setattr("src.infra.ffmpeg.audio_processor.run_process", run)

    info = await processor.probe(source)

    assert info.duration_ms == 500
    cmd = run.await_args.args[0]
    assert cmd[0] == "ffprobe"
    assert "-select_streams" in cmd
    assert str(source) in cmd


async def test_normalize_writes_via_temp_file(
    processor: FFmpegAudioProcessor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.mp3"
    source.write_bytes(b"data")
    target = tmp_path / "normalized.wav"

    async def fake_run_to_file(cmd: list[str], destination: Path, *, timeout: float = 600) -> None:
        destination.write_bytes(b"WAVDATA")  # noqa: ASYNC240

    monkeypatch.setattr("src.infra.ffmpeg.audio_processor.run_process_to_file", fake_run_to_file)

    await processor.normalize(source, target, sample_rate=16_000, channels=1)

    assert target.read_bytes() == b"WAVDATA"
    tmp = target.with_name(f".{target.stem}.{os.getpid()}.tmp{target.suffix}")
    assert not tmp.exists()


async def test_extract_invokes_ffmpeg_with_chunk_bounds(
    processor: FFmpegAudioProcessor,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "normalized.wav"
    source.write_bytes(b"data")
    target = tmp_path / "000001.wav"
    chunk = AudioChunk(
        index=1,
        start_ms=250,
        end_ms=1_000,
        accepted_start_ms=300,
        accepted_end_ms=900,
    )

    captured: dict[str, Any] = {}

    async def fake_run_to_file(cmd: list[str], destination: Path, *, timeout: float = 600) -> None:
        captured["args"] = cmd
        destination.write_bytes(b"CHUNK")  # noqa: ASYNC240

    monkeypatch.setattr("src.infra.ffmpeg.audio_processor.run_process_to_file", fake_run_to_file)

    await processor.extract(source, target, chunk)

    assert target.read_bytes() == b"CHUNK"
    assert "atrim=start=0.250:end=1.000,asetpts=PTS-STARTPTS" in captured["args"]


async def test_probe_missing_source(processor: FFmpegAudioProcessor, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        await processor.probe(tmp_path / "missing.wav")


async def test_normalize_rejects_non_positive_sample_rate(
    processor: FFmpegAudioProcessor,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"data")

    with pytest.raises(ValueError, match="sample_rate"):
        await processor.normalize(source, tmp_path / "out.wav", sample_rate=0)
