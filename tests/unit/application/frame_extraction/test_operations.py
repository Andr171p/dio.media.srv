"""Гарантии prepare_extract_frames: допустимый MIME, метаданные и фиксация execution.

Принятие не-видео или запись плана без зафиксированных encoder-параметров даёт
недетерминированный decode и расхождение fingerprint при retry.
"""

import pytest
from pydantic import ValidationError

from src.application.frame_extraction.dtos import ExtractFramesExecution, ExtractFramesSpec
from src.application.frame_extraction.exceptions import UnsupportedVideoInputError
from src.application.frame_extraction.operations import prepare_extract_frames
from src.domain.assets import Asset
from tests.support.factories.assets import build_file_meta, build_ready_asset

pytestmark = pytest.mark.unit

_SPEC = ExtractFramesSpec(timestamps_ms=(0, 1500))


@pytest.mark.parametrize(
    "content_type",
    [
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "video/x-matroska",
        "video/x-msvideo",
        "video/mp2t",
        "video/3gpp",
    ],
)
def test_prepare_accepts_supported_video_mime(content_type: str) -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type=content_type, filename="clip.bin"))

    execution = prepare_extract_frames(asset, _SPEC)

    assert execution["selection"] == "hold_last"


@pytest.mark.parametrize("content_type", ["image/png", "image/jpeg", "audio/wav", "audio/mpeg"])
def test_prepare_rejects_image_and_audio_inputs(content_type: str) -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type=content_type))

    with pytest.raises(UnsupportedVideoInputError):
        prepare_extract_frames(asset, _SPEC)


def test_prepare_rejects_missing_asset_metadata() -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="demo.mp4"))
    asset.meta = None

    with pytest.raises(UnsupportedVideoInputError, match="metadata"):
        prepare_extract_frames(asset, _SPEC)


def test_prepare_freezes_execution_fields(video_asset: Asset) -> None:
    dumped = prepare_extract_frames(video_asset, _SPEC)
    execution = ExtractFramesExecution.model_validate(dumped)

    assert dumped == {
        "extraction_version": execution.extraction_version,
        "selection": "hold_last",
        "jpeg_quality": 90,
        "jpeg_subsample": "444",
    }

    with pytest.raises(ValidationError):
        execution.jpeg_quality = 80
