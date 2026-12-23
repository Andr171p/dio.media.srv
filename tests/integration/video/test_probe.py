"""Гарантия: ``FFprobeVideoProber`` описывает только пригодные для анализа дорожки и
корректно задаёт начало общей временной шкалы.

- обложка (``attached_pic``) не считается видеодорожкой, а декодер отказывается её декодировать;
- файл без звука даёт пустой ``audio_streams``;
- у MPEG-TS ненулевой ``origin_us`` (стартовые PTS мультиплексора), длительность считается
  от него, а не от нуля.

Провал означает анализ обложки вместо видео, попытку извлечь несуществующий звук или сдвиг
всех timestamps на стартовую задержку контейнера.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from src.application.video.exceptions import UnsupportedVideoError
from src.infra.ffmpeg.video.probe import FFprobeVideoProber
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]


@pytest.fixture
def clip_with_cover(make_video: Callable[..., Path], run_ffmpeg: Callable[..., None]) -> Path:
    video = make_video("plain.mp4", duration_s=1, size="160x90", rate=5)
    cover = video.with_name("cover.png")
    run_ffmpeg("-f", "lavfi", "-i", "color=c=blue:size=64x64", "-frames:v", "1", str(cover))
    target = video.with_name("with_cover.mp4")
    run_ffmpeg(
        "-i",
        str(video),
        "-i",
        str(cover),
        "-map",
        "0",
        "-map",
        "1",
        "-c",
        "copy",
        "-c:v:1",
        "png",
        "-disposition:v:1",
        "attached_pic",
        str(target),
    )

    return target


async def test_cover_art_is_excluded_from_video_streams_when_file_has_attached_picture(
    clip_with_cover: Path,
    prober: FFprobeVideoProber,
) -> None:
    info = await prober.probe(clip_with_cover)

    assert [(stream.index, stream.codec) for stream in info.video_streams] == [(0, "h264")]


def test_decoder_refuses_attached_picture_when_stream_index_points_to_cover(
    clip_with_cover: Path,
    decoder: PyAvVideoDecoder,
) -> None:
    with pytest.raises(UnsupportedVideoError):  # noqa: SIM117
        with decoder.candidates(
            clip_with_cover,
            stream_index=1,
            origin_us=0,
            start_ms=0,
            end_ms=None,
            interval_ms=1000,
            thumbnail_side=128,
        ) as candidates:
            next(candidates)


async def test_audio_streams_are_empty_when_file_has_no_audio(
    make_video: Callable[..., Path],
    prober: FFprobeVideoProber,
) -> None:
    source = make_video("silent.mp4", duration_s=1, size="160x90", rate=5)

    info = await prober.probe(source)

    assert info.audio_streams == ()
    assert len(info.video_streams) == 1


async def test_origin_is_container_start_when_file_is_mpegts(
    make_video: Callable[..., Path],
    prober: FFprobeVideoProber,
) -> None:
    source = make_video("clip.ts", duration_s=2, size="160x90", rate=5, output_args=("-f", "mpegts"))

    info = await prober.probe(source)

    assert "mpegts" in info.formats
    assert info.origin_us > 0
    assert info.video_streams[0].start_us == info.origin_us
    assert info.duration_ms == pytest.approx(2_000, abs=200)
