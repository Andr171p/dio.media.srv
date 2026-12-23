"""Размер wire-контрактов ``video_analysis`` в истории Temporal.

Гарантия: ``VideoExecutionPlan``, вход батча и ``AssembleVideoInput`` остаются далеко от лимита
payload Temporal (2 MiB) даже на максимальном бюджете кадров и самом длинном пользовательском prompt.
Провал означает ``BlobSizeExceedsLimit`` на ``PREPARE_VIDEO_PLAN`` / ``ASSEMBLE_VIDEO_RESULTS``
и падение задачи уже после оплаченной подготовки видео.
"""

from typing import Any

from dataclasses import replace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from temporalio.contrib.pydantic import pydantic_data_converter

from src.application.inference import ModelRef
from src.application.ocr.config import OcrConfig
from src.application.ocr.dtos import OcrSpec
from src.application.ocr.types import OcrMode
from src.application.transcription.config import TranscriptionConfig
from src.application.video.types import FrameSelectionReason
from src.application.video_analysis.dtos import PreparedFrame, PreparedVideoManifest, TimeRange, VideoAnalysisSpec
from src.application.video_analysis.operations import plan_video_analysis
from src.application.video_analysis.targets import visual_step
from src.application.video_analysis.types import VideoAnalysisMode
from src.application.vision.config import VisionConfig
from src.application.vision.dtos import VisionSpec
from src.application.vision.types import VisionMode
from src.domain.processing import ProcessingJob, ProcessingStatus
from src.infra.temporal.activities.video import build_video_execution_plan
from src.infra.temporal.contracts import AssembleVideoInput, BatchImageItem, TaskOutcome, VideoAudioOutcome
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job

pytestmark = pytest.mark.unit

MiB = 1024 * 1024
PAYLOAD_BUDGET = int(1.5 * MiB)
MAX_PROMPT = "я" * 4000
MAX_FRAMES = 2_000


def _payload_size(value: Any) -> int:
    (payload,) = pydantic_data_converter.payload_converter.to_payloads([value])
    return len(payload.data)


def _accuracy_job(*, frames_budget: int, prompt: str) -> ProcessingJob:
    spec = VideoAnalysisSpec(
        mode=VideoAnalysisMode.ACCURACY,
        ocr=OcrSpec(mode=OcrMode.ACCURACY),
        vision=VisionSpec(mode=VisionMode.ACCURACY, prompt=prompt),
        max_visual_frames=frames_budget,
    )
    execution = plan_video_analysis(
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
        recognizers={},
    )
    asset = build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="lecture.mp4"))
    return make_processing_job(
        asset=asset,
        operation="video_analysis",
        status=ProcessingStatus.RUNNING,
        spec=spec.model_dump(mode="json"),
        execution=execution.model_dump(mode="json"),
    )


def _full_manifest(job: ProcessingJob, *, frames_count: int) -> PreparedVideoManifest:
    generation_id = uuid4()
    duration_ms = 7_200_000
    frames = tuple(
        PreparedFrame(
            index=index,
            timestamp_ms=index * (duration_ms // frames_count),
            object_key=f"processing/{job.id}/preparation/{generation_id}/frames/{index:08d}.png",
            sha256="a" * 64,
            size_bytes=3_500_000,
            width=1920,
            height=1080,
            reason=FrameSelectionReason.LOCAL_CHANGE,
        )
        for index in range(frames_count)
    )
    return PreparedVideoManifest(
        job_id=job.id,
        generation_id=generation_id,
        source_asset_id=job.asset_id,
        source_key="assets/lecture.mp4",
        source_version_id="v1",
        fingerprint=job.fingerprint,
        origin_us=0,
        duration_ms=duration_ms,
        processed_range=TimeRange(start_ms=0, end_ms=duration_ms),
        video_stream_index=0,
        frames=frames,
        candidates_count=frames_count * 16,
        selection_budget_exhausted=True,
        sampling_version="1",
        preparation_version="1",
    )


def test_video_plan_with_max_frames_and_longest_prompt_fits_payload_budget() -> None:
    job = _accuracy_job(frames_budget=MAX_FRAMES, prompt=MAX_PROMPT)
    manifest = _full_manifest(job, frames_count=MAX_FRAMES)

    plan = build_video_execution_plan(job, manifest, max_frame_bytes=2 * 1024**3, recognition_concurrency=8)

    assert len(plan.frames) == MAX_FRAMES
    assert plan.vision is not None and plan.vision.execution.prompt.endswith(MAX_PROMPT)
    assert _payload_size(plan) < PAYLOAD_BUDGET


def test_video_plan_does_not_repeat_prompt_per_frame() -> None:
    short_job = _accuracy_job(frames_budget=900, prompt="кратко")
    long_job = _accuracy_job(frames_budget=900, prompt=MAX_PROMPT)
    small = build_video_execution_plan(
        short_job,
        _full_manifest(short_job, frames_count=900),
        max_frame_bytes=2 * 1024**3,
        recognition_concurrency=8,
    )

    large = build_video_execution_plan(
        long_job,
        _full_manifest(long_job, frames_count=900),
        max_frame_bytes=2 * 1024**3,
        recognition_concurrency=8,
    )

    prompt_bytes = len(MAX_PROMPT.encode("utf-8"))
    assert _payload_size(large) - _payload_size(small) < 2 * prompt_bytes


def test_vision_batch_carries_prompt_once_for_sixteen_frames() -> None:
    job = _accuracy_job(frames_budget=900, prompt=MAX_PROMPT)
    plan = build_video_execution_plan(
        job,
        _full_manifest(job, frames_count=16),
        max_frame_bytes=2 * 1024**3,
        recognition_concurrency=8,
    )
    assert plan.vision is not None

    batch = replace(
        plan.vision,
        items=tuple(BatchImageItem(step=visual_step(f.index, "vision"), source=f.source) for f in plan.frames),
    )

    assert len(batch.tasks()) == 16
    assert _payload_size(batch) < 64 * 1024


def test_assemble_input_for_max_frames_fits_payload_budget() -> None:
    job_id = uuid4()
    outcomes = {
        capability: {
            visual_step(index, capability): TaskOutcome(step=visual_step(index, capability), call_id=uuid4())
            for index in range(MAX_FRAMES)
        }
        for capability in ("ocr", "vision")
    }

    request = AssembleVideoInput(
        job_id=job_id,
        ocr_outcomes=outcomes["ocr"],
        vision_outcomes=outcomes["vision"],
        audio_outcome=VideoAudioOutcome(transcript_ready=True),
    )

    assert _payload_size(request) < PAYLOAD_BUDGET


def test_spec_rejects_frame_budget_above_payload_safe_cap() -> None:
    with pytest.raises(ValidationError):
        VideoAnalysisSpec(vision=VisionSpec(), max_visual_frames=MAX_FRAMES + 1)
