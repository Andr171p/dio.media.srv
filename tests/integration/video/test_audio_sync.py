"""Гарантия: синхронизированное аудио вырезается по общей временной шкале медиа-записи.

``FFmpegAudioProcessor.extract_synchronized`` для ``AudioSlice`` в координатах видео (``origin_us``
из ``FFprobeVideoProber``) обязан:

- вернуть WAV ровно на ``duration_ms`` (16 kHz, mono, ``sample_count`` кадров);
- учесть задержку старта аудиодорожки относительно видео, дополнив тишиной начало
  диапазона, если звук ещё не начался;
- сохранить положение событий: тональный импульс в абсолютные 12.0 с после
  ``merge_chunk_transcripts(offset_ms=start_ms)`` оказывается на 12.0 с глобальной шкалы.

Провал означает рассинхрон транскрипта и видео: субтитры и поиск по речи указывают
на неверные моменты, а соседние чанки перекрываются или теряют речь.
"""

import shutil
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from src.application.audio.dtos import AudioChunk, AudioInfo
from src.application.audio.synchronization import SYNCHRONIZED_CHANNELS, SYNCHRONIZED_SAMPLE_RATE, AudioSlice
from src.application.transcription.dtos import Transcript, TranscriptionSpec, TranscriptSegment
from src.application.transcription.merging import merge_chunk_transcripts
from src.application.video.probe import VideoInfo
from src.infra.ffmpeg.audio.processor import FFmpegAudioProcessor
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.video.probe import FFprobeVideoProber

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_AUDIO_DELAY_S = 2.5
_DURATION_S = 25
# Время в выражении aevalsrc — локальное время дорожки: импульсы на абсолютных 3.0 с и 12.0 с.
_TONE_BURSTS = "if(between(t,0.5,0.7)+between(t,9.5,10.0),0.5*sin(2*PI*1000*t),0)"

_TOLERANCE_MS = 50
_ONSET_THRESHOLD = 0.1 * np.iinfo(np.int16).max
_MAX_OUTPUT_BYTES = 16 * 1024**2


@pytest.fixture(scope="module")
def delayed_audio_clip(tmp_path_factory: pytest.TempPathFactory, run_ffmpeg: Callable[..., None]) -> Path:
    target = tmp_path_factory.mktemp("audio_sync") / "delayed_audio.mp4"
    run_ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:size=160x90:rate=5:duration={_DURATION_S}",
        "-itsoffset",
        str(_AUDIO_DELAY_S),
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc=exprs='{_TONE_BURSTS}':s=48000:d={_DURATION_S - _AUDIO_DELAY_S}",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(target),
    )

    return target


@pytest.fixture(scope="module")
def processor(media_tools_config: MediaToolsConfig) -> FFmpegAudioProcessor:
    return FFmpegAudioProcessor(media_tools_config)


async def _probe_delayed(prober: FFprobeVideoProber, source: Path) -> VideoInfo:
    info = await prober.probe(source)
    (audio,) = info.audio_streams
    assert audio.start_us is not None
    assert audio.start_us - info.origin_us >= (_AUDIO_DELAY_S - 0.1) * 1_000_000, "audio track must start late"

    return info


async def _extract(
    processor: FFmpegAudioProcessor,
    info: VideoInfo,
    source: Path,
    target: Path,
    *,
    start_ms: int,
    end_ms: int,
) -> AudioInfo:
    audio_slice = AudioSlice(
        stream_index=info.audio_streams[0].index,
        origin_us=info.origin_us,
        start_ms=start_ms,
        end_ms=end_ms,
    )

    return await processor.extract_synchronized(
        source,
        target,
        audio_slice=audio_slice,
        max_output_bytes=_MAX_OUTPUT_BYTES,
    )


def _read_wav(path: Path) -> NDArray[np.int16]:
    with wave.open(str(path), "rb") as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)


def _tone_onset_ms(samples: NDArray[np.int16]) -> int:
    loud = np.flatnonzero(np.abs(samples.astype(np.int32)) > _ONSET_THRESHOLD)
    assert loud.size, "tone burst not found"

    return int(loud[0]) * 1000 // SYNCHRONIZED_SAMPLE_RATE


async def test_wav_has_exact_slice_length_when_slice_is_inside_audio_track(
    delayed_audio_clip: Path,
    tmp_path: Path,
    prober: FFprobeVideoProber,
    processor: FFmpegAudioProcessor,
) -> None:
    info = await _probe_delayed(prober, delayed_audio_clip)
    target = tmp_path / "slice.wav"

    audio = await _extract(processor, info, delayed_audio_clip, target, start_ms=10_000, end_ms=20_000)

    assert (audio.duration_ms, audio.sample_rate, audio.channels) == (
        10_000,
        SYNCHRONIZED_SAMPLE_RATE,
        SYNCHRONIZED_CHANNELS,
    )
    with wave.open(str(target), "rb") as wav:
        assert (wav.getnframes(), wav.getframerate(), wav.getnchannels()) == (160_000, 16_000, 1)


async def test_tone_keeps_absolute_position_when_audio_track_starts_after_video(
    delayed_audio_clip: Path,
    tmp_path: Path,
    prober: FFprobeVideoProber,
    processor: FFmpegAudioProcessor,
) -> None:
    info = await _probe_delayed(prober, delayed_audio_clip)
    target = tmp_path / "slice.wav"

    await _extract(processor, info, delayed_audio_clip, target, start_ms=10_000, end_ms=20_000)

    assert _tone_onset_ms(_read_wav(target)) == pytest.approx(12_000 - 10_000, abs=_TOLERANCE_MS)


async def test_merged_segment_lands_on_global_timeline_when_chunk_offset_is_applied(
    delayed_audio_clip: Path,
    tmp_path: Path,
    prober: FFprobeVideoProber,
    processor: FFmpegAudioProcessor,
) -> None:
    info = await _probe_delayed(prober, delayed_audio_clip)
    target = tmp_path / "slice.wav"
    audio = await _extract(processor, info, delayed_audio_clip, target, start_ms=10_000, end_ms=20_000)
    onset_ms = _tone_onset_ms(_read_wav(target))
    chunk = AudioChunk(index=0, start_ms=0, end_ms=audio.duration_ms, accepted_start_ms=0, accepted_end_ms=10_000)
    transcript = Transcript(
        duration_ms=audio.duration_ms,
        segments=(TranscriptSegment(id="0", speaker=None, text="beep", started_ms=onset_ms, ended_ms=onset_ms + 500),),
    )

    merged = merge_chunk_transcripts(
        [(chunk, transcript)],
        spec=TranscriptionSpec(),
        duration_ms=audio.duration_ms,
        offset_ms=10_000,
    )

    (segment,) = merged.segments
    assert segment.started_ms == pytest.approx(12_000, abs=_TOLERANCE_MS)


async def test_slice_is_padded_with_silence_when_it_starts_before_audio_track(
    delayed_audio_clip: Path,
    tmp_path: Path,
    prober: FFprobeVideoProber,
    processor: FFmpegAudioProcessor,
) -> None:
    info = await _probe_delayed(prober, delayed_audio_clip)
    target = tmp_path / "head.wav"

    audio = await _extract(processor, info, delayed_audio_clip, target, start_ms=0, end_ms=5_000)

    samples = _read_wav(target)
    assert audio.duration_ms == 5_000
    assert samples.size == 5_000 * SYNCHRONIZED_SAMPLE_RATE // 1000
    assert _tone_onset_ms(samples) == pytest.approx(3_000, abs=_TOLERANCE_MS)
