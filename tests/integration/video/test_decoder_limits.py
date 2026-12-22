"""Гарантия: ``PyAvVideoDecoder`` детерминированно отказывает на неподдерживаемом и
слишком большом видео, а отмена прерывает декодирование и освобождает native resources.

- HDR (PQ) и interlaced видео отклоняются ``UnsupportedVideoError`` вместо выдачи
  кадров с неверными цветами / гребёнкой;
- ``max_decoded_frames`` и ``max_frame_side`` из ``PyAvConfig`` дают ``VideoLimitExceededError``;
- ``cancelled`` прерывает итерацию ``VideoDecodingCancelledError``; после этого исходный файл
  можно удалить (на Windows это доказывает, что handle контейнера закрыт).
- ``prepare_frames`` при отмене не пишет новых PNG, но и не удаляет уже записанные:
  очистка workspace — ответственность вызывающего (``anyio.TemporaryDirectory`` в
  ``application.video_analysis.preparation.prepare_video``).

Провал означает OCR/vision на испорченных кадрах, исчерпание CPU/памяти воркера на
вредоносных файлах или «залипшую» отмену с утечкой файловых дескрипторов.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import SamplingPolicy
from src.application.video.exceptions import (
    UnsupportedVideoError,
    VideoDecodingCancelledError,
    VideoLimitExceededError,
)
from src.application.video.preparation import VideoSlice, prepare_frames
from src.infra.video.decoders.av.config import PyAvConfig
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_CANCEL_AFTER = 5


def _drain(
    decoder: PyAvVideoDecoder,
    source: Path,
    *,
    seen: list[int] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> list[int]:
    seen = [] if seen is None else seen

    with decoder.candidates(
        source,
        stream_index=0,
        origin_us=0,
        start_ms=0,
        end_ms=None,
        interval_ms=100,
        thumbnail_side=128,
        cancelled=cancelled,
    ) as candidates:
        for candidate in candidates:
            seen.append(candidate.timestamp_ms)

    return seen


@pytest.fixture
def plain_clip(make_video: Callable[..., Path]) -> Path:
    return make_video("plain.mp4", duration_s=2, rate=10)


def test_hdr_pq_video_is_rejected_when_candidates_are_iterated(
    make_video: Callable[..., Path],
    decoder: PyAvVideoDecoder,
) -> None:
    source = make_video(
        "hdr.mp4",
        duration_s=1,
        rate=5,
        output_args=("-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"),
    )

    with pytest.raises(UnsupportedVideoError, match="HDR"):
        _drain(decoder, source)


def test_interlaced_video_is_rejected_when_candidates_are_iterated(
    make_video: Callable[..., Path],
    decoder: PyAvVideoDecoder,
) -> None:
    source = make_video(
        "interlaced.mp4",
        duration_s=1,
        rate=5,
        output_args=("-flags", "+ilme+ildct", "-x264-params", "interlaced=1:tff=1"),
    )

    with pytest.raises(UnsupportedVideoError, match="Interlaced"):
        _drain(decoder, source)


def test_decoding_stops_when_decoded_frame_count_exceeds_limit(plain_clip: Path) -> None:
    decoder = PyAvVideoDecoder(PyAvConfig(max_decoded_frames=5))

    with pytest.raises(VideoLimitExceededError):
        _drain(decoder, plain_clip)


def test_decoding_is_refused_when_frame_side_exceeds_limit(plain_clip: Path) -> None:
    decoder = PyAvVideoDecoder(PyAvConfig(max_frame_side=160))

    with pytest.raises(VideoLimitExceededError):
        _drain(decoder, plain_clip)


def test_iteration_raises_cancelled_when_callback_fires_after_fifth_candidate(
    plain_clip: Path,
    decoder: PyAvVideoDecoder,
) -> None:
    seen: list[int] = []

    with pytest.raises(VideoDecodingCancelledError):
        _drain(decoder, plain_clip, seen=seen, cancelled=lambda: len(seen) >= _CANCEL_AFTER)

    assert len(seen) == _CANCEL_AFTER


def test_source_file_is_released_when_decoding_is_cancelled(
    plain_clip: Path,
    decoder: PyAvVideoDecoder,
) -> None:
    seen: list[int] = []
    with pytest.raises(VideoDecodingCancelledError):
        _drain(decoder, plain_clip, seen=seen, cancelled=lambda: len(seen) >= _CANCEL_AFTER)

    plain_clip.unlink()

    assert not plain_clip.exists()


def test_prepare_frames_stops_writing_frames_when_cancelled_after_fifth_frame(
    plain_clip: Path,
    tmp_path: Path,
    decoder: PyAvVideoDecoder,
) -> None:
    workspace = tmp_path / "frames"
    workspace.mkdir()
    policy = SamplingPolicy(
        candidate_interval_ms=100,
        min_selection_interval_ms=0,
        refresh_interval_ms=1_000,
        thumbnail_side=128,
        global_change_threshold=0.5,
        local_change_threshold=0.5,
        max_selected_frames=100,
    )

    def accept_all(_candidate: FrameCandidate, _needs_coverage: bool) -> str:
        return "accepted"

    def five_frames_written() -> bool:
        return sum(1 for _ in workspace.iterdir()) >= _CANCEL_AFTER

    with pytest.raises(VideoDecodingCancelledError):
        prepare_frames(
            plain_clip,
            workspace,
            video_slice=VideoSlice(stream_index=0, origin_us=0, start_ms=0, end_ms=2_000),
            policy=policy,
            decoder=decoder,
            selector=accept_all,
            max_total_bytes=64 * 1024**2,
            cancelled=five_frames_written,
        )

    assert sorted(path.name for path in workspace.iterdir()) == [f"{index:08d}.png" for index in range(_CANCEL_AFTER)]
    plain_clip.unlink()
    assert not plain_clip.exists()
