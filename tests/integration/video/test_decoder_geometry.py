"""Гарантия: ``PyAvVideoDecoder`` отдаёт кадры в display-геометрии, а не в coded-геометрии.

- display matrix (поворот смартфона) применяется так же, как это делает ffmpeg autorotate:
  портретное видео не превращается в «лежащее», а метка в углу оказывается в том же углу;
- неквадратные пиксели (SAR) растягиваются до отображаемой ширины.

Провал означает, что OCR/vision получают повёрнутые или сплюснутые кадры: текст не
распознаётся, координаты объектов не совпадают с тем, что видит пользователь.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import pyvips
from numpy.typing import NDArray

from src.application.video.decoder import FrameCandidate
from src.infra.video.decoders.av.decoder import PyAvVideoDecoder

_HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg/ffprobe not installed"),
]

_MARKER_BOX = "drawbox=x=0:y=0:w=60:h=40:color=red:t=fill"


def _first_candidate(decoder: PyAvVideoDecoder, source: Path) -> tuple[FrameCandidate, pyvips.Image]:
    with decoder.candidates(
        source,
        stream_index=0,
        origin_us=0,
        start_ms=0,
        end_ms=None,
        interval_ms=1000,
        thumbnail_side=128,
    ) as candidates:
        candidate = next(candidates)
        image = pyvips.Image.new_from_buffer(candidate.materialize().content, "")

    return candidate, image


def _rgb(image: pyvips.Image) -> NDArray[np.uint8]:
    return np.ndarray(
        buffer=image.write_to_memory(),
        dtype=np.uint8,
        shape=(image.height, image.width, image.bands),
    )[..., :3]


def _red_marker_corner(rgb: NDArray[np.uint8]) -> tuple[str, str]:
    pixels = rgb.astype(np.int16)
    red = (pixels[..., 0] > 160) & (pixels[..., 1] < 90) & (pixels[..., 2] < 90)
    rows, cols = np.nonzero(red)
    assert rows.size, "red marker not found"

    height, width, _ = rgb.shape
    vertical = "top" if rows.mean() < height / 2 else "bottom"
    horizontal = "left" if cols.mean() < width / 2 else "right"

    return vertical, horizontal


@pytest.fixture
def make_rotated(make_video: Callable[..., Path], run_ffmpeg: Callable[..., None]) -> Callable[[int], Path]:
    def make(rotation: int) -> Path:
        landscape = make_video(
            "landscape.mp4",
            duration_s=1,
            rate=5,
            source="color=c=gray",
            video_filter=_MARKER_BOX,
        )
        rotated = landscape.with_name(f"rotated_{rotation}.mp4")
        run_ffmpeg("-display_rotation:v:0", str(rotation), "-i", str(landscape), "-c", "copy", str(rotated))

        return rotated

    return make


@pytest.mark.parametrize("rotation", [90, -90])
def test_frame_is_portrait_when_landscape_stream_has_quarter_turn_display_matrix(
    rotation: int,
    make_rotated: Callable[[int], Path],
    decoder: PyAvVideoDecoder,
) -> None:
    source = make_rotated(rotation)

    candidate, image = _first_candidate(decoder, source)

    assert (image.width, image.height) == (180, 320)
    assert (candidate.signature.source_width, candidate.signature.source_height) == (180, 320)
    assert candidate.signature.width < candidate.signature.height


@pytest.mark.parametrize("rotation", [90, -90, 180])
def test_marker_lands_in_same_corner_as_ffmpeg_autorotate_when_display_matrix_is_set(
    rotation: int,
    make_rotated: Callable[[int], Path],
    run_ffmpeg: Callable[..., None],
    decoder: PyAvVideoDecoder,
) -> None:
    source = make_rotated(rotation)
    reference_png = source.with_suffix(".reference.png")
    run_ffmpeg("-i", str(source), "-frames:v", "1", str(reference_png))
    reference = pyvips.Image.new_from_file(str(reference_png))

    _, image = _first_candidate(decoder, source)

    assert (image.width, image.height) == (reference.width, reference.height)
    assert _red_marker_corner(_rgb(image)) == _red_marker_corner(_rgb(reference))


def test_frame_is_stretched_to_display_width_when_pixels_are_anamorphic(
    make_video: Callable[..., Path],
    decoder: PyAvVideoDecoder,
) -> None:
    source = make_video("anamorphic.mp4", duration_s=1, rate=5, video_filter="setsar=4/3")

    candidate, image = _first_candidate(decoder, source)

    assert (image.width, image.height) == (round(320 * 4 / 3), 180)
    assert (candidate.signature.source_width, candidate.signature.source_height) == (427, 180)
