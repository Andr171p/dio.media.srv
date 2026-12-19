import shutil
from pathlib import Path

import pytest

from src.application.audio.dtos import AudioChunk
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.exceptions import FFmpegError
from src.infra.ffmpeg.audio_processor import FFmpegAudioProcessor
from src.infra.ffmpeg.utils import run_process

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]


@pytest.fixture
def processor() -> FFmpegAudioProcessor:
    return FFmpegAudioProcessor(MediaToolsConfig(command_timeout=60.0))


async def _make_sine(
    path: Path,
    *,
    sample_rate: int = 48_000,
    duration_s: float = 1.0,
    channels: int = 2,
) -> None:
    await run_process(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration_s}",
            "-ac",
            str(channels),
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            str(path),
        ],
        timeout=30,
    )


async def test_normalize_and_probe_mono_16k(processor: FFmpegAudioProcessor, tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    target = tmp_path / "normalized.wav"
    await _make_sine(source, sample_rate=48_000, duration_s=0.5, channels=2)

    source_info = await processor.probe(source)
    assert source_info.sample_rate == 48_000
    assert source_info.channels == 2
    assert source_info.duration_ms == pytest.approx(500, abs=20)

    await processor.normalize(source, target, sample_rate=16_000, channels=1)

    info = await processor.probe(target)
    assert info.sample_rate == 16_000
    assert info.channels == 1
    assert info.codec == "pcm_s16le"
    assert info.duration_ms == pytest.approx(500, abs=20)


async def test_extract_chunk_duration(processor: FFmpegAudioProcessor, tmp_path: Path) -> None:
    source = tmp_path / "normalized.wav"
    chunk_path = tmp_path / "chunk.wav"
    await _make_sine(source, sample_rate=16_000, duration_s=1.0, channels=1)

    chunk = AudioChunk(
        index=0,
        start_ms=200,
        end_ms=700,
        accepted_start_ms=250,
        accepted_end_ms=650,
    )

    await processor.extract(source, chunk_path, chunk)

    info = await processor.probe(chunk_path)
    assert info.duration_ms == pytest.approx(500, abs=20)
    assert info.sample_rate == 16_000
    assert info.channels == 1


async def test_probe_rejects_non_audio(processor: FFmpegAudioProcessor, tmp_path: Path) -> None:
    bogus = tmp_path / "not-audio.bin"
    bogus.write_bytes(b"not a media file")

    with pytest.raises(FFmpegError):
        await processor.probe(bogus)
