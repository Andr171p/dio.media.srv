"""Unit tests for video_analysis capability planning, timeline assembly, and audio offset shifting."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from src.application.audio.dtos import AudioChunk
from src.application.inference import InferenceResponse, InferenceResultRef, ModelRef, StoredInferenceResponse
from src.application.ocr.config import OcrConfig
from src.application.ocr.dtos import OcrResult, OcrSpec
from src.application.transcription.config import TranscriptionConfig
from src.application.transcription.dtos import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord
from src.application.transcription.merging import merge_chunk_transcripts
from src.application.video.types import FrameSelectionReason
from src.application.video_analysis.assembly import TIMELINE_ARTIFACT_TYPE, assemble_video_analysis, build_visual_tasks
from src.application.video_analysis.dtos import PreparedFrame, PreparedVideoManifest, TimeRange, VideoAnalysisSpec
from src.application.video_analysis.keys import timeline_result_key
from src.application.video_analysis.operations import prepare_video_analysis
from src.application.video_analysis.targets import visual_step
from src.application.video_analysis.types import VideoFailurePolicy
from src.application.vision.config import VisionConfig
from src.application.vision.dtos import VisionSpec
from src.domain.assets import generated_asset_id
from src.domain.processing import ProcessingStatus
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.storage import FakeObjectStorage

pytestmark = pytest.mark.unit


class _StubSpeechRecognizer:
    def validate(self, spec: TranscriptionSpec, *, model: str) -> None:
        del spec, model

    async def recognize(
        self,
        audio: Path,
        spec: TranscriptionSpec,
        *,
        model: str,
        duration_ms: int,
    ) -> InferenceResponse[Transcript]:
        del audio, spec, model
        return InferenceResponse(result=Transcript(duration_ms=duration_ms, segments=()))


def _configs():
    ocr_cfg = OcrConfig(
        fast_model=ModelRef(provider="rapidocr", id="ocr-fast"),
        accuracy_model=ModelRef(provider="yandex_cloud", id="page"),
    )
    vision_cfg = VisionConfig()
    stt_cfg = TranscriptionConfig(
        fast_model=ModelRef(provider="aitunnel", id="whisper-1"),
        accurate_model=ModelRef(provider="yandex_cloud", id="general"),
    )
    return ocr_cfg, vision_cfg, stt_cfg


def test_prepare_video_analysis_reuses_capability_planners() -> None:
    ocr_cfg, vision_cfg, stt_cfg = _configs()
    asset = build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="demo.mp4"))
    spec = VideoAnalysisSpec(
        ocr=OcrSpec(),
        vision=VisionSpec(),
        transcription=TranscriptionSpec(),
        max_visual_frames=50,
    )

    execution_raw = prepare_video_analysis(
        asset,
        spec,
        ocr_config=ocr_cfg,
        vision_config=vision_cfg,
        supported_vision_models={"aitunnel": ("gemini-3.5-flash-lite", "gpt-5.4-mini")},
        transcription_config=stt_cfg,
        recognizers={"aitunnel": _StubSpeechRecognizer(), "yandex_cloud": _StubSpeechRecognizer()},
    )

    assert execution_raw["sampling"]["max_selected_frames"] == 50
    assert execution_raw["ocr"]["model"]["id"] == "ocr-fast"
    assert execution_raw["vision"]["model"]["provider"] == "aitunnel"
    assert execution_raw["transcription"]["model"]["provider"] == "yandex_cloud"


def test_merge_chunk_transcripts_shifts_by_global_video_offset() -> None:
    chunk = AudioChunk(index=0, start_ms=0, end_ms=2_000, accepted_start_ms=0, accepted_end_ms=2_000)
    raw = Transcript(
        language="ru",
        duration_ms=2_000,
        segments=(
            TranscriptSegment(
                id="s1",
                speaker=None,
                text="привет мир",
                started_ms=100,
                ended_ms=1_500,
                words=(
                    TranscriptWord(text="привет", started_ms=100, ended_ms=700),
                    TranscriptWord(text="мир", started_ms=800, ended_ms=1_500),
                ),
            ),
        ),
    )

    merged = merge_chunk_transcripts(
        [(chunk, raw)],
        spec=TranscriptionSpec(word_timestamps=True),
        duration_ms=2_000,
        offset_ms=60_000,
    )

    seg = merged.segments[0]
    assert seg.started_ms == 60_100
    assert seg.ended_ms == 61_500
    assert seg.words is not None
    assert seg.words[0].started_ms == 60_100
    assert seg.words[1].ended_ms == 61_500


@pytest.mark.asyncio
async def test_assemble_video_analysis_writes_timeline_jsonl_and_handles_best_effort() -> None:
    ocr_cfg, vision_cfg, stt_cfg = _configs()
    asset = build_ready_asset(meta=build_file_meta(content_type="video/mp4", filename="demo.mp4"))
    spec = VideoAnalysisSpec(
        ocr=OcrSpec(),
        vision=VisionSpec(),
        transcription=None,
        failure_policy=VideoFailurePolicy.BEST_EFFORT,
    )
    execution = prepare_video_analysis(
        asset,
        spec,
        ocr_config=ocr_cfg,
        vision_config=vision_cfg,
        supported_vision_models={"aitunnel": ("gemini-3.5-flash-lite", "gpt-5.4-mini")},
        transcription_config=stt_cfg,
        recognizers={},
    )
    job = make_processing_job(
        asset=asset,
        operation="video_analysis",
        status=ProcessingStatus.RUNNING,
        spec=spec.model_dump(mode="json"),
        execution=execution,
    )
    frame = PreparedFrame(
        index=0,
        timestamp_ms=1_000,
        object_key=f"processing/{job.id}/preparation/frames/00000000.png",
        sha256="a" * 64,
        size_bytes=256,
        width=640,
        height=360,
        reason=FrameSelectionReason.INITIAL,
    )
    manifest = PreparedVideoManifest(
        job_id=job.id,
        generation_id=uuid4(),
        source_asset_id=asset.id,
        source_key="assets/video.mp4",
        source_version_id="v1",
        fingerprint=job.fingerprint,
        origin_us=0,
        duration_ms=10_000,
        processed_range=TimeRange(start_ms=0, end_ms=10_000),
        video_stream_index=0,
        frames=(frame,),
        candidates_count=5,
        sampling_version="1",
        preparation_version="1",
    )

    ocr_tasks, vision_tasks = build_visual_tasks(
        job,
        manifest,
        source_key="assets/video.mp4",
        source_version_id="v1",
        max_frame_bytes=1024 * 1024,
    )
    assert len(ocr_tasks) == 1 and ocr_tasks[0].source.kind == "normalized"
    assert len(vision_tasks) == 1 and vision_tasks[0].source.kind == "normalized"

    storage = FakeObjectStorage()
    ocr_call_id = uuid4()
    ocr_key = f"processing/{job.id}/inference/{ocr_call_id}/response.json"
    storage.objects[ocr_key] = (
        StoredInferenceResponse[OcrResult](
            call_id=ocr_call_id,
            job_id=job.id,
            source_key=frame.object_key,
            result=OcrResult(text="Слайд 1", width=640, height=360, lines=()),
        )
        .model_dump_json(by_alias=True)
        .encode()
    )

    # Vision failed on this frame (None ref) -> BEST_EFFORT publishes partial timeline!
    assembled = await assemble_video_analysis(
        job,
        manifest,
        source_key="assets/video.mp4",
        source_version_id="v1",
        ocr_refs={visual_step(0, "ocr"): InferenceResultRef(call_id=ocr_call_id, object_key=ocr_key)},
        vision_refs={},
        transcript_ready=False,
        audio_failed_count=0,
        storage=storage,
    )

    assert assembled.has_timeline is True
    assert assembled.result.partial is True
    assert assembled.result.ocr_completed_count == 1
    assert assembled.result.vision_completed_count == 0
    assert assembled.result.failed_inferences_count == 1
    assert assembled.result.timeline_asset_id == generated_asset_id(job.id, TIMELINE_ARTIFACT_TYPE)
    assert timeline_result_key(job.id) in storage.objects
