"""Экспорт OCR, Vision & VideoAnalysis workflow histories для replay tests."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.application.transcription.types import RecognitionMode
from src.domain.processing import ProcessingStatus
from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.names import ActivityName
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_CLOUD_TASK_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
    STORAGE_QUEUE,
)
from src.infra.temporal.workflows.ocr import OcrWorkflow
from src.infra.temporal.workflows.video_analysis import VideoAnalysisWorkflow
from src.infra.temporal.workflows.vision import VisionWorkflow
from tests.integration.temporal.test_direct_processing_workflow import DIRECT_OPERATIONS, DirectOperation, Lifecycle
from tests.integration.temporal.test_ocr_workflow import OcrFakes
from tests.integration.temporal.test_video_analysis_workflow import (
    VideoFakes,
    blocked_fan_out,
    cancel_when_polling,
    video_workers,
)

OCR_OUT = Path(__file__).resolve().parents[2] / "resources" / "temporal" / "histories" / "ocr"
VISION_OUT = Path(__file__).resolve().parents[2] / "resources" / "temporal" / "histories" / "vision"
VIDEO_OUT = Path(__file__).resolve().parents[2] / "resources" / "temporal" / "histories" / "video_analysis"


def _write_history(path: Path, history: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = history.to_json() if hasattr(history, "to_json") else json.dumps({"events": []})
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload), encoding="utf-8")


async def _export_ocr(name: str, *, fail_recognize: bool = False, start_status: ProcessingStatus | None = None) -> None:
    status = start_status or ProcessingStatus.RUNNING
    fakes = OcrFakes(start_status=status, fail_recognize=fail_recognize)
    processing, ocr_local, ocr_cloud, core, security, storage = fakes.activities()
    _, start_queue = WORKFLOW_ROUTES["ocr"]

    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        Worker(env.client, task_queue=PROCESSING_TASK_QUEUE, activities=processing, workflows=[OcrWorkflow]),
        Worker(env.client, task_queue=OCR_LOCAL_TASK_QUEUE, activities=ocr_local),
        Worker(env.client, task_queue=OCR_CLOUD_TASK_QUEUE, activities=ocr_cloud),
        Worker(env.client, task_queue=CORE_QUEUE, activities=core),
        Worker(env.client, task_queue=SECURITY_QUEUE, activities=security),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=storage),
    ):
        handle = await env.client.start_workflow(
            OcrWorkflow.run,
            fakes.job_id,
            id=f"ocr-history-{name}-{fakes.job_id}",
            task_queue=start_queue,
        )
        with contextlib.suppress(WorkflowFailureError):
            await handle.result()

        _write_history(OCR_OUT / f"{name}.json", await handle.fetch_history())


async def _export_vision(
    name: str,
    *,
    retry_publication: bool = False,
    cancelled: bool = False,
) -> None:
    vision_op: DirectOperation = DIRECT_OPERATIONS[1].values[0]  # type: ignore[assignment]
    lifecycle = Lifecycle(
        status=ProcessingStatus.CANCELLING if cancelled else ProcessingStatus.RUNNING,
        retry_publication=retry_publication,
    )

    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        Worker(
            env.client,
            task_queue=PROCESSING_TASK_QUEUE,
            workflows=[VisionWorkflow],
            activities=lifecycle.processing_activities(vision_op),
        ),
        Worker(env.client, task_queue=CORE_QUEUE, activities=lifecycle.core_activities()),
        Worker(env.client, task_queue=STORAGE_QUEUE, activities=lifecycle.storage_activities()),
        Worker(env.client, task_queue=vision_op.compute_queue, activities=lifecycle.compute_activities()),
    ):
        handle = await env.client.start_workflow(
            VisionWorkflow.run,
            lifecycle.job_id,
            id=f"vision-history-{name}-{lifecycle.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )
        with contextlib.suppress(WorkflowFailureError):
            await handle.result()

        _write_history(VISION_OUT / f"{name}.json", await handle.fetch_history())


async def _export_video(name: str, fakes: VideoFakes, *, cancel: bool = False) -> None:
    async with (
        await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter) as env,
        video_workers(env, fakes),
    ):
        handle = await env.client.start_workflow(
            VideoAnalysisWorkflow.run,
            fakes.job_id,
            id=f"video-history-{name}-{fakes.job_id}",
            task_queue=PROCESSING_TASK_QUEUE,
        )
        if cancel:
            await cancel_when_polling(handle, fakes)
        with contextlib.suppress(WorkflowFailureError):
            await handle.result()

        _write_history(VIDEO_OUT / f"{name}.json", await handle.fetch_history())


async def main() -> None:
    await _export_ocr("success")
    await _export_ocr("failed", fail_recognize=True)
    await _export_ocr("cancelled", start_status=ProcessingStatus.CANCELLING)
    await _export_ocr("recovery", start_status=ProcessingStatus.SUCCEEDED)

    await _export_vision("success")
    await _export_vision("publication-retry", retry_publication=True)
    await _export_vision("cancelled", cancelled=True)

    await _export_video("strict_full", VideoFakes(frames=20))
    await _export_video(
        "best_effort_retry",
        VideoFakes(
            frames=20,
            ocr_provider="yandex_cloud",
            best_effort=True,
            retryable_frames={"ocr": frozenset({5}), "vision": frozenset({3, 11})},
            failing_activity=ActivityName.PREPARE_AUDIO_CHUNKS,
        ),
    )
    await _export_video("cancelled", blocked_fan_out(), cancel=True)


if __name__ == "__main__":
    asyncio.run(main())
