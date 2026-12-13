"""Экспорт OCR workflow histories для replay tests.

Запуск (нужен temporal test env / локальный Temporal):
    uv run python -m tests.integration.temporal.export_ocr_histories

Пишет JSON в tests/resources/temporal/histories/ocr/.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from temporalio.worker import Worker

from src.infra.temporal.dispatch import WORKFLOW_ROUTES
from src.infra.temporal.queues import (
    CORE_QUEUE,
    OCR_CLOUD_TASK_QUEUE,
    OCR_LOCAL_TASK_QUEUE,
    PROCESSING_TASK_QUEUE,
    SECURITY_QUEUE,
)
from src.infra.temporal.workflows.ocr import OcrWorkflow
from tests.integration.temporal.test_ocr_workflow import OcrFakes

OUT = Path(__file__).resolve().parents[2] / "resources" / "temporal" / "histories" / "ocr"


async def _export_one(name: str, *, fail_recognize: bool = False, start_status=None) -> None:
    from temporalio.testing import WorkflowEnvironment

    from src.domain.processing import ProcessingStatus

    status = start_status or ProcessingStatus.RUNNING
    fakes = OcrFakes(start_status=status, fail_recognize=fail_recognize)
    processing, ocr_local, ocr_cloud, core, security = fakes.activities()
    _, start_queue = WORKFLOW_ROUTES["ocr"]

    async with await WorkflowEnvironment.start_time_skipping() as env:
        async with (
            Worker(env.client, task_queue=PROCESSING_TASK_QUEUE, activities=processing),
            Worker(env.client, task_queue=OCR_LOCAL_TASK_QUEUE, activities=ocr_local, workflows=[OcrWorkflow]),
            Worker(env.client, task_queue=OCR_CLOUD_TASK_QUEUE, activities=ocr_cloud),
            Worker(env.client, task_queue=CORE_QUEUE, activities=core),
            Worker(env.client, task_queue=SECURITY_QUEUE, activities=security),
        ):
            handle = await env.client.start_workflow(
                OcrWorkflow.run,
                fakes.job_id,
                id=f"ocr-history-{name}-{fakes.job_id}",
                task_queue=start_queue,
            )
            try:
                await handle.result()
            except Exception:  # noqa: BLE001 — failed/cancelled histories тоже нужны
                pass

            history = await handle.fetch_history()
            OUT.mkdir(parents=True, exist_ok=True)
            path = OUT / f"{name}.json"
            # WorkflowHistory has to_json in newer SDK; fallback to dict dump.
            payload = history.to_json() if hasattr(history, "to_json") else json.dumps({"events": []})
            if isinstance(payload, str):
                path.write_text(payload, encoding="utf-8")
            else:
                path.write_text(json.dumps(payload), encoding="utf-8")
            print(f"wrote {path}")


async def main() -> None:
    from src.domain.processing import ProcessingStatus

    await _export_one("success")
    await _export_one("failed", fail_recognize=True)
    await _export_one("cancelled", start_status=ProcessingStatus.CANCELLING)
    await _export_one("recovery", start_status=ProcessingStatus.SUCCEEDED)


if __name__ == "__main__":
    asyncio.run(main())
