import wave
from pathlib import Path

from src.application.audio.dtos import AudioInfo
from src.application.audio.synchronization import SYNCHRONIZED_CHANNELS, SYNCHRONIZED_SAMPLE_RATE, AudioSlice
from src.application.video.exceptions import VideoLimitExceededError
from src.infra.ffmpeg.config import MediaToolsConfig
from src.infra.ffmpeg.exceptions import FFmpegError

_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpegts"

_WAV_HEADER_RESERVE = 4096

_INVALID_WAV_SAMP_WIDTH = 2


def validate_audio_budget(audio_slice: AudioSlice, *, max_output_bytes: int) -> None:
    pcm_bytes = audio_slice.sample_count * SYNCHRONIZED_CHANNELS * 2

    if max_output_bytes <= 0 or pcm_bytes + _WAV_HEADER_RESERVE > max_output_bytes:
        raise VideoLimitExceededError("Synchronized audio exceeds workspace limit")


def build_synchronized_audio_cmd(config: MediaToolsConfig, source: Path, audio_slice: AudioSlice) -> list[str]:
    rate = SYNCHRONIZED_SAMPLE_RATE
    count = audio_slice.sample_count

    seconds, millis = divmod(audio_slice.duration_ms, 1000)
    duration = f"{seconds}.{millis:03d}"

    audio_filter = ",".join(
        (
            "asettb=1/1000000",
            f"asetpts=PTS-({audio_slice.absolute_start_us})",
            f"atrim=start=0:end={duration}",
            f"aresample={rate}:precision=28:async=1:first_pts=0:min_comp=0.001:min_hard_comp=0.001",
            f"apad=whole_len={count}",
            f"atrim=end_sample={count}",
            "asetpts=N/SR/TB",
        ),
    )

    limits = config.ffprobe.limits
    threads = str(config.ffmpeg.threads)

    return [
        config.ffmpeg.path,
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-xerror",  # позволяет не продолжать обработку после обнаруженных FFmpeg ошибок декодирования.
        "-copyts",  # сохраняет исходные timestamps для дальнейшей нормализации.
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        _FORMATS,
        "-max_streams",
        str(limits.max_streams),
        "-max_alloc",
        str(limits.max_allocation_bytes),
        "-threads",
        threads,
        "-i",
        str(source.resolve()),
        "-map",
        f"0:{audio_slice.stream_index}",  # использует глобальный индекс, который мы получили из VideoProber.
        "-vn",
        "-sn",
        "-dn",
        "-filter_threads",
        threads,
        "-af",
        audio_filter,
        "-ac",
        str(SYNCHRONIZED_CHANNELS),
        "-ar",
        str(rate),
        "-c:a",
        "pcm_s16le",
        "-threads",
        threads,
        "-f",
        "wav",  # явно задаёт контейнер.
    ]


def inspect_synchronized_wav(target: Path, audio_slice: AudioSlice, *, max_output_bytes: int) -> AudioInfo:
    size = target.stat().st_size

    if size > max_output_bytes:
        raise VideoLimitExceededError("Synchronized audio exceeds workspace limit")

    try:
        with wave.open(str(target), "rb") as wav:
            rate = wav.getframerate()
            channels = wav.getnchannels()
            sample_count = wav.getnframes()

            if (
                rate != SYNCHRONIZED_SAMPLE_RATE
                or channels != SYNCHRONIZED_CHANNELS
                or wav.getsampwidth() != _INVALID_WAV_SAMP_WIDTH
                or wav.getcomptype() != "NONE"
                or sample_count != audio_slice.sample_count
                or size < sample_count * channels * 2
            ):
                raise FFmpegError(
                    "Unexpected synchronized WAV layout",
                )

    except (wave.Error, EOFError) as exc:
        raise FFmpegError("Invalid synchronized WAV") from exc

    return AudioInfo(
        duration_ms=audio_slice.duration_ms,
        sample_rate=rate,
        channels=channels,
        codec="pcm_s16le",
        bit_rate=rate * channels * 16,
    )
