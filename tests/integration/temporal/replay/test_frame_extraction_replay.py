"""Replay-защита FrameExtractionWorkflow от nondeterminism при рефакторинге.

Histories кладутся в ``tests/resources/temporal/histories/frame_extraction/``
с прогона fake activities:

- ``success`` — extract, N stage, publish, purge;
- ``retry`` — retryable отказ extract, затем успех;
- ``cancelled`` — отмена во время extract.

Провал означает, что изменение порядка команд workflow сломает уже запущенные задачи извлечения при деплое.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.replay]

HISTORIES = Path(__file__).resolve().parents[3] / "resources" / "temporal" / "histories" / "frame_extraction"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["success", "retry", "cancelled"])
async def test_frame_extraction_workflow_replay_when_history_present(name: str) -> None:
    history_path = HISTORIES / f"{name}.json"
    if not history_path.is_file():
        pytest.skip(f"FrameExtraction history fixture missing: {history_path.name}")

    from temporalio.client import WorkflowHistory
    from temporalio.contrib.pydantic import pydantic_data_converter
    from temporalio.worker import Replayer

    from src.infra.temporal.workflows.frame_extraction import FrameExtractionWorkflow

    history = WorkflowHistory.from_json("frame-extraction-replay", history_path.read_text(encoding="utf-8"))
    await Replayer(workflows=[FrameExtractionWorkflow], data_converter=pydantic_data_converter).replay_workflow(history)
