"""Гарантия: анализ диапазона ``[start_ms, end_ms)`` использует keyframe seek и не выходит за окно.

- кандидаты лежат строго внутри запрошенного окна и идут по сетке ``interval_ms``;
- декодирование начинается с ближайшего предшествующего keyframe, а не с начала файла
  (проверяется лимитом ``max_decoded_frames``, которого хватает только при seek);
- ``prepare_frames`` считает и сохраняет только кандидатов окна.

Провал означает, что анализ последней минуты часового видео декодирует весь файл
(время и CPU воркера), либо в результат попадают кадры чужого диапазона.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import SamplingPolicy
from src.application.video.exceptions import VideoLimitExceededError
from src.application.video.preparation import VideoSlice, prepare_frames
from src.infra.ffmpeg.video.probe import FFprobeVideoProber
from src.infra.video.decoders.av.config import PyAvConfig
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_START_MS = 42_000
_END_MS = 48_000
_INTERVAL_MS = 500

# 10 fps, keyframe каждые 15 с: ближайший keyframe перед 42 с — 30 с (~180 кадров до конца окна).
_SEEK_FRAME_BUDGET = 200


@pytest.fixture
def sparse_keyframe_clip(make_video: Callable[..., Path]) -> Path:
    return make_video(
        "sparse_gop.mp4",
        duration_s=60,
        size="160x90",
        rate=10,
        output_args=("-x264-params", "keyint=150:min-keyint=150:scenecut=0"),
    )


def _window_timestamps(decoder: PyAvVideoDecoder, source: Path, *, origin_us: int) -> list[int]:
    with decoder.candidates(
        source,
        stream_index=0,
        origin_us=origin_us,
        start_ms=_START_MS,
        end_ms=_END_MS,
        interval_ms=_INTERVAL_MS,
        thumbnail_side=128,
    ) as candidates:
        return [candidate.timestamp_ms for candidate in candidates]


async def test_candidates_follow_interval_grid_inside_window_when_time_range_is_requested(
    sparse_keyframe_clip: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(sparse_keyframe_clip)

    timestamps = _window_timestamps(decoder, sparse_keyframe_clip, origin_us=info.origin_us)

    assert timestamps == list(range(_START_MS, _END_MS, _INTERVAL_MS))


async def test_decoding_starts_from_preceding_keyframe_when_seek_is_enabled(
    sparse_keyframe_clip: Path,
    prober: FFprobeVideoProber,
) -> None:
    info = await prober.probe(sparse_keyframe_clip)
    decoder = PyAvVideoDecoder(PyAvConfig(max_decoded_frames=_SEEK_FRAME_BUDGET))

    timestamps = _window_timestamps(decoder, sparse_keyframe_clip, origin_us=info.origin_us)

    assert len(timestamps) == (_END_MS - _START_MS) // _INTERVAL_MS


async def test_whole_prefix_is_decoded_when_seek_is_disabled(
    sparse_keyframe_clip: Path,
    prober: FFprobeVideoProber,
) -> None:
    info = await prober.probe(sparse_keyframe_clip)
    decoder = PyAvVideoDecoder(PyAvConfig(max_decoded_frames=_SEEK_FRAME_BUDGET, seek_enabled=False))

    with pytest.raises(VideoLimitExceededError):
        _window_timestamps(decoder, sparse_keyframe_clip, origin_us=info.origin_us)


@pytest.mark.parametrize("b_frames", ["0", "2"], ids=["no-b-frames", "b-frames"])
async def test_seek_yields_same_candidates_as_sequential_decoding_when_container_is_mpegts(
    b_frames: str,
    make_video: Callable[..., Path],
    prober: FFprobeVideoProber,
) -> None:
    source = make_video(
        "sparse_gop.ts",
        duration_s=20,
        size="160x90",
        rate=10,
        output_args=("-bf", b_frames, "-x264-params", "keyint=50:min-keyint=50:scenecut=0", "-f", "mpegts"),
    )
    info = await prober.probe(source)
    window = {"start_ms": 12_300, "end_ms": 14_000, "interval_ms": _INTERVAL_MS, "thumbnail_side": 128}
    with PyAvVideoDecoder(PyAvConfig(seek_enabled=False)).candidates(
        source, stream_index=0, origin_us=info.origin_us, **window
    ) as candidates:
        sequential = [candidate.timestamp_ms for candidate in candidates]
    assert sequential == [12_300, 12_800, 13_300, 13_800]

    with PyAvVideoDecoder(PyAvConfig(seek_enabled=True)).candidates(
        source, stream_index=0, origin_us=info.origin_us, **window
    ) as candidates:
        sought = [candidate.timestamp_ms for candidate in candidates]

    assert sought == sequential


async def test_prepare_frames_counts_only_window_candidates_when_time_range_is_requested(
    sparse_keyframe_clip: Path,
    tmp_path: Path,
    prober: FFprobeVideoProber,
    decoder: PyAvVideoDecoder,
) -> None:
    info = await prober.probe(sparse_keyframe_clip)
    workspace = tmp_path / "frames"
    workspace.mkdir()
    policy = SamplingPolicy(
        candidate_interval_ms=_INTERVAL_MS,
        min_selection_interval_ms=0,
        refresh_interval_ms=1_000,
        thumbnail_side=128,
        global_change_threshold=0.5,
        local_change_threshold=0.5,
        max_selected_frames=100,
    )

    def accept_all(_candidate: FrameCandidate, _needs_coverage: bool) -> str:
        return "accepted"

    prepared = prepare_frames(
        sparse_keyframe_clip,
        workspace,
        video_slice=VideoSlice(stream_index=0, origin_us=info.origin_us, start_ms=_START_MS, end_ms=_END_MS),
        policy=policy,
        decoder=decoder,
        selector=accept_all,
        max_total_bytes=64 * 1024**2,
    )

    assert prepared.candidates_count == (_END_MS - _START_MS) // _INTERVAL_MS
    assert prepared.budget_blocked_candidates == 0
    assert [frame.timestamp_ms for frame in prepared.frames] == list(range(_START_MS, _END_MS, _INTERVAL_MS))
    assert sorted(workspace.iterdir()) == [frame.path for frame in prepared.frames]
