"""Общие builders для unit-тестов video_analysis: job с зафиксированным планом и валидный manifest."""

from collections.abc import Callable
from uuid import uuid4

import pytest

from src.application.inference import ModelRef
from src.application.ocr.config import OcrConfig
from src.application.transcription.config import TranscriptionConfig
from src.application.video.types import FrameSelectionReason
from src.application.video_analysis.dtos import (
    PreparedFrame,
    PreparedVideoManifest,
    TimeRange,
    VideoAnalysisExecution,
    VideoAnalysisSpec,
)
from src.application.video_analysis.keys import prepared_audio_key, prepared_frame_key
from src.application.video_analysis.operations import prepare_video_analysis
from src.application.vision.config import VisionConfig
from src.domain.assets import Asset
from src.domain.processing import ProcessingJob, ProcessingStatus
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.recognizers import FakeSpeechRecognizer


@pytest.fixture
def video_asset() -> Asset:
    return build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="demo.mp4"))


@pytest.fixture
def make_video_job(video_asset: Asset) -> Callable[..., ProcessingJob]:
    """Job ``video_analysis`` с execution, построенным настоящим планировщиком."""

    def _make(spec: VideoAnalysisSpec, *, status: ProcessingStatus = ProcessingStatus.RUNNING) -> ProcessingJob:
        recognizer = FakeSpeechRecognizer()
        execution = prepare_video_analysis(
            video_asset,
            spec,
            ocr_config=OcrConfig(
                fast_model=ModelRef(provider="rapidocr", id="ocr-fast"),
                accuracy_model=ModelRef(provider="yandex_cloud", id="page"),
            ),
            vision_config=VisionConfig(),
            supported_vision_models={"aitunnel": ("gemini-3.5-flash-lite", "gpt-5.4-mini")},
            transcription_config=TranscriptionConfig(
                fast_model=ModelRef(provider="aitunnel", id="whisper-1"),
                accurate_model=ModelRef(provider="yandex_cloud", id="general"),
            ),
            recognizers={"aitunnel": recognizer, "yandex_cloud": recognizer},
        )
        return make_processing_job(
            asset=video_asset,
            operation="video_analysis",
            status=status,
            spec=spec.model_dump(mode="json"),
            execution=execution,
        )

    return _make


@pytest.fixture
def make_manifest() -> Callable[..., PreparedVideoManifest]:
    """Валидный для job manifest: полный диапазон, без gaps, модальности согласно spec."""

    def _make(
        job: ProcessingJob,
        *,
        source_key: str,
        source_version_id: str | None,
        duration_ms: int = 10_000,
        frames_count: int | None = None,
    ) -> PreparedVideoManifest:
        spec = VideoAnalysisSpec.model_validate(job.spec)
        execution = VideoAnalysisExecution.model_validate(job.execution)
        has_visual = spec.ocr is not None or spec.vision is not None
        has_audio = spec.transcription is not None
        count = (2 if has_visual else 0) if frames_count is None else frames_count
        generation_id = uuid4()

        frames = tuple(
            PreparedFrame(
                index=index,
                timestamp_ms=index * 1_000,
                object_key=prepared_frame_key(job.id, generation_id, index),
                sha256=f"{index + 1:064x}",
                size_bytes=256,
                width=640,
                height=360,
                reason=FrameSelectionReason.INITIAL if index == 0 else FrameSelectionReason.PERIODIC,
            )
            for index in range(count)
        )

        return PreparedVideoManifest(
            job_id=job.id,
            generation_id=generation_id,
            source_asset_id=job.asset_id,
            source_key=source_key,
            source_version_id=source_version_id,
            fingerprint=job.fingerprint,
            origin_us=0,
            duration_ms=duration_ms,
            processed_range=TimeRange(start_ms=0, end_ms=duration_ms),
            video_stream_index=0 if has_visual else None,
            audio_stream_index=1 if has_audio else None,
            audio_object_key=prepared_audio_key(job.id, generation_id) if has_audio else None,
            audio_start_ms=0 if has_audio else None,
            audio_sha256="b" * 64 if has_audio else None,
            audio_size_bytes=1_024 if has_audio else None,
            frames=frames,
            candidates_count=count * 2,
            selection_budget_exhausted=has_visual and count == execution.sampling.max_selected_frames,
            sampling_version=execution.sampling_version,
            preparation_version=execution.preparation_version,
        )

    return _make
