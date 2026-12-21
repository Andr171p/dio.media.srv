"""Replay-защита OcrWorkflow от nondeterminism при рефакторинге.

Histories кладутся в ``tests/resources/temporal/histories/ocr/``.
Пока fixtures не записаны с реального прогона — тесты skip.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.replay]

HISTORIES = Path(__file__).resolve().parents[3] / "resources" / "temporal" / "histories" / "ocr"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["success", "failed", "cancelled", "recovery"])
async def test_ocr_workflow_replay_when_history_present(name: str) -> None:
    history_path = HISTORIES / f"{name}.json"
    if not history_path.is_file():
        pytest.skip(f"OCR history fixture missing: {history_path.name}")

    from temporalio.client import WorkflowHistory
    from temporalio.contrib.pydantic import pydantic_data_converter
    from temporalio.worker import Replayer

    from src.infra.temporal.workflows.ocr import OcrWorkflow

    history = WorkflowHistory.from_json("ocr-replay", history_path.read_text(encoding="utf-8"))
    await Replayer(workflows=[OcrWorkflow], data_converter=pydantic_data_converter).replay_workflow(history)
