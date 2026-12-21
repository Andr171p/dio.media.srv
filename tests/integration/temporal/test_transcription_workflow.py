"""TranscriptionWorkflow orchestration with fake activities on real task queues."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from temporalio import activity
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.audio.dtos import AudioChunk
from src.application.inference import InferenceResultRef, ModelRef
from src.application.ingestion.dtos import ScanTarget
from src.application.transcription.dtos import (
    PreparedRecognition,
    RecognitionTarget,
    RecognitionTask,
    TranscriptionSpec,
)
from src.application.transcription.routing import TranscriptionRoute
from src.application.transcription.types import RecognitionMode
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.vo import BlobRef
from src.domain.processing import ProcessingStatus
from src.infra.temporal.contracts import (
    ApplySecurityReportInput,
    AssembleTranscriptInput,
    CompleteProcessingInput,
    PrepareAudioChunksInput,
    ScanOutcome,
    StageArtifactInput,
    TaskOutcome,
    TranscriptionPlan,
)
from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
    STORAGE_QUEUE,
    TRANSCRIPTION_TASK_QUEUE,
)
from src.infra.temporal.workflows.transcription import TranscriptionWorkflow

pytestmark = pytest.mark.integration


class TranscriptionFakes:
    def __init__(
        self,
        *,
        start_status: ProcessingStatus = ProcessingStatus.RUNNING,
        mode: RecognitionMode = RecognitionMode.DIRECT,
        targets: int = 1,
        asset_already_ready: bool = False,
    ) -> None:
        self.job_id = uuid4()
        self.start_status = start_status
        self.mode = mode
        self.targets = targets
        self.asset_already_ready = asset_already_ready
        self.asset_id = uuid4()

        self.start_calls: list[UUID] = []
        self.prepare_calls: list[UUID] = []
        self.recognize_calls: list[tuple[UUID, str]] = []
        self.merge_calls: list[UUID] = []
        self.stage_calls: list[UUID] = []
        self.resolve_calls: list[UUID] = []
        self.scan_calls: list[ScanTarget] = []
        self.apply_calls: list[ApplySecurityReportInput] = []
        self.publish_calls: list[tuple[UUID, UUID]] = []
        self.purge_calls: list[UUID] = []
        self.confirm_calls: list[UUID] = []
        self.fail_calls: list[tuple[UUID, str]] = []

    def _prepared(self) -> PreparedRecognition:
        prepared_targets: list[RecognitionTarget] = []
        for index in range(self.targets):
            start = index * 1000
            end = start + 1000
            chunk = AudioChunk(
                index=index,
                start_ms=start,
                end_ms=end,
                accepted_start_ms=start,
                accepted_end_ms=end,
            )
            prepared_targets.append(RecognitionTarget(object_key=f"chunk-{index}.wav", chunk=chunk))

        return PreparedRecognition(
            mode=self.mode,
            duration_ms=self.targets * 1000,
            targets=tuple(prepared_targets),
        )

    def activities(self) -> tuple[list, list, list, list, list]:
        fakes = self

        @activity.defn(name=ActivityName.START_PROCESSING)
        async def start_processing(job_id: UUID) -> ProcessingStatus:
            fakes.start_calls.append(job_id)
            return fakes.start_status

        @activity.defn(name=ActivityName.CONFIRM_PROCESSING_CANCELLATION)
        async def confirm_cancellation(job_id: UUID) -> ProcessingStatus:
            fakes.confirm_calls.append(job_id)
            return ProcessingStatus.CANCELLED

        @activity.defn(name=ActivityName.REQUEST_PROCESSING_CANCELLATION)
        async def request_cancellation(job_id: UUID) -> ProcessingStatus:
            return ProcessingStatus.CANCELLED

        @activity.defn(name=ActivityName.FAIL_PROCESSING)
        async def fail_processing(job_id: UUID, failure_code: str) -> ProcessingStatus:
            fakes.fail_calls.append((job_id, failure_code))
            return ProcessingStatus.FAILED

        @activity.defn(name=ActivityName.BUILD_TRANSCRIPTION_PLAN)
        async def build_plan(job_id: UUID) -> TranscriptionPlan:
            return TranscriptionPlan(
                job_id=job_id,
                source_key=f"assets/{job_id}/audio.wav",
                source_version_id=None,
                spec=TranscriptionSpec(),
                route=TranscriptionRoute(model=ModelRef(provider="aitunnel", id="whisper-1"), mode=fakes.mode),
                output_key=f"processing/{job_id}/result/transcript.json",
            )

        @activity.defn(name=ActivityName.PREPARE_AUDIO_CHUNKS)
        async def prepare(request: PrepareAudioChunksInput) -> PreparedRecognition:
            fakes.prepare_calls.append(request.job_id)
            return fakes._prepared()

        @activity.defn(name=ActivityName.EXECUTE_SPEECH_BATCH)
        async def recognize_batch(tasks: tuple[RecognitionTask, ...]) -> tuple[TaskOutcome, ...]:
            outcomes: list[TaskOutcome] = []
            for task in tasks:
                fakes.recognize_calls.append((task.target.job_id, task.target.step))
                outcomes.append(
                    TaskOutcome(
                        step=task.target.step,
                        ref=InferenceResultRef(
                            call_id=uuid4(),
                            object_key=f"result-{task.chunk_target.chunk.index}.json",
                        ),
                    )
                )
            return tuple(outcomes)

        @activity.defn(name=ActivityName.ASSEMBLE_TRANSCRIPT)
        async def assemble(request: AssembleTranscriptInput) -> str:
            fakes.merge_calls.append(request.job_id)
            return request.output_key

        @activity.defn(name=ActivityName.FINALIZE_TRANSCRIPTION)
        async def finalize(job_id: UUID) -> dict[str, object]:
            return {"duration_ms": fakes.targets * 1000, "segments_count": fakes.targets}

        @activity.defn(name=ActivityName.STAGE_ARTIFACT)
        async def stage(request: StageArtifactInput) -> UUID:
            fakes.stage_calls.append(request.job_id)
            return fakes.asset_id

        @activity.defn(name=ActivityName.RESOLVE_SCAN_TARGET)
        async def resolve_scan_target(asset_id: UUID) -> ScanTarget | None:
            fakes.resolve_calls.append(asset_id)
            if fakes.asset_already_ready:
                return None
            return ScanTarget(
                asset_id=asset_id,
                blob=BlobRef(storage_id="primary", key=f"assets/{asset_id}/transcript.json"),
                size_bytes=128,
            )

        @activity.defn(name=ActivityName.SCAN_ASSET)
        async def scan_asset(target: ScanTarget) -> ScanOutcome:
            fakes.scan_calls.append(target)
            now = datetime.now(UTC)
            return ScanOutcome(
                report=SecurityReport(
                    blob=target.blob,
                    verdict=SecurityVerdict.CLEAN,
                    scanner="clamav",
                    scanner_version="1.4.2",
                    policy_version="v1",
                    scanned_at=now,
                    signature_database_at=now - timedelta(hours=1),
                    scanned_bytes=target.size_bytes,
                    sha256="a" * 64,
                ),
            )

        @activity.defn(name=ActivityName.APPLY_SECURITY_REPORT)
        async def apply_report(request: ApplySecurityReportInput) -> None:
            fakes.apply_calls.append(request)

        @activity.defn(name=ActivityName.COMPLETE_PROCESSING)
        async def complete(request: CompleteProcessingInput) -> None:
            for item in request.artifacts:
                fakes.publish_calls.append((request.job_id, item.asset_id))

        @activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
        async def purge(job_id: UUID) -> None:
            fakes.purge_calls.append(job_id)

        processing = [
            start_processing,
            confirm_cancellation,
            request_cancellation,
            fail_processing,
            build_plan,
            finalize,
            stage,
            complete,
        ]
        transcription = [prepare, recognize_batch, assemble]
        core = [resolve_scan_target, apply_report]
        security = [scan_asset]
        storage = [purge]
        return processing, transcription, core, security, storage


async def _execute(fakes: TranscriptionFakes) -> None:
    processing, transcription, core, security, storage = fakes.activities()
    _, start_queue = WORKFLOW_ROUTES["transcribe"]

    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            activities=processing,
            workflows=[TranscriptionWorkflow],
        ),
        Worker(env.client, task_queue=TRANSCRIPTION_TASK_QUEUE, activities=transcription),
        Worker(env.client, task_queue=CORE_QUEUE, activities=core),
        Worker(env.client, task_queue=SECURITY_QUEUE, activities=security),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=storage),
    ):
        await env.client.execute_workflow(
            TranscriptionWorkflow.run,
            fakes.job_id,
            id=f"processing:{fakes.job_id}",
            task_queue=start_queue,
        )


@pytest.mark.asyncio
async def test_cancelling_job_is_confirmed_without_recognition() -> None:
    fakes = TranscriptionFakes(start_status=ProcessingStatus.CANCELLING)

    await _execute(fakes)

    assert fakes.start_calls == [fakes.job_id]
    assert fakes.confirm_calls == [fakes.job_id]
    assert fakes.prepare_calls == []
    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == [fakes.job_id]


@pytest.mark.asyncio
async def test_terminal_job_does_not_start_recognition() -> None:
    fakes = TranscriptionFakes(start_status=ProcessingStatus.SUCCEEDED)

    await _execute(fakes)

    assert fakes.start_calls == [fakes.job_id]
    assert fakes.prepare_calls == []
    assert fakes.recognize_calls == []
    assert fakes.publish_calls == []
    assert fakes.purge_calls == []


@pytest.mark.asyncio
async def test_direct_recognition_happy_path_publishes_after_security() -> None:
    fakes = TranscriptionFakes(mode=RecognitionMode.DIRECT, targets=2)

    await _execute(fakes)

    assert fakes.prepare_calls == [fakes.job_id]
    assert len(fakes.recognize_calls) == 2
    assert fakes.merge_calls == [fakes.job_id]
    assert fakes.stage_calls == [fakes.job_id]
    assert fakes.resolve_calls == [fakes.asset_id]
    assert len(fakes.scan_calls) == 1
    assert len(fakes.apply_calls) == 1
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]
    assert fakes.purge_calls == [fakes.job_id]
    assert fakes.fail_calls == []


@pytest.mark.asyncio
async def test_already_ready_asset_skips_scan_and_publishes() -> None:
    fakes = TranscriptionFakes(targets=1, asset_already_ready=True)

    await _execute(fakes)

    assert fakes.resolve_calls == [fakes.asset_id]
    assert fakes.scan_calls == []
    assert fakes.apply_calls == []
    assert fakes.publish_calls == [(fakes.job_id, fakes.asset_id)]
    assert fakes.purge_calls == [fakes.job_id]
