"""Общие builders для unit-тестов frame_extraction: video asset и job с зафиксированным планом."""

from collections.abc import Callable

import pytest

from src.application.frame_extraction.dtos import ExtractFramesSpec
from src.application.frame_extraction.operations import prepare_extract_frames
from src.domain.assets import Asset
from src.domain.processing import ProcessingJob, ProcessingStatus
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job


@pytest.fixture
def video_asset() -> Asset:
    return build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="demo.mp4"))


@pytest.fixture
def make_extract_job(video_asset: Asset) -> Callable[..., ProcessingJob]:
    """Job ``frame_extraction`` с execution, построенным настоящим ``prepare_extract_frames``."""

    def _make(spec: ExtractFramesSpec, *, status: ProcessingStatus = ProcessingStatus.RUNNING) -> ProcessingJob:
        return make_processing_job(
            asset=video_asset,
            operation="frame_extraction",
            status=status,
            spec=spec.model_dump(mode="json"),
            execution=prepare_extract_frames(video_asset, spec),
        )

    return _make
