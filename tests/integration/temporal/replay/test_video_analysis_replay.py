"""Replay-защита VideoAnalysisWorkflow от nondeterminism при рефакторинге.

Histories кладутся в ``tests/resources/temporal/histories/video_analysis/`` скриптом
``tests/integration/temporal/export_ocr_histories.py``:

- ``strict_full`` - OCR, Vision и DIRECT-транскрипция, микро-батчи 16 + 4;
- ``best_effort_retry`` - облачный OCR и Vision с частичными ретраями после ``retry_after``, падение аудио-ветки;
- ``cancelled`` - отмена посреди fan-out во время async polling транскрипции.

Провал означает, что изменение порядка команд workflow сломает уже запущенные видео-задачи при деплое.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.replay]

HISTORIES = Path(__file__).resolve().parents[3] / "resources" / "temporal" / "histories" / "video_analysis"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["strict_full", "best_effort_retry", "cancelled"])
async def test_video_analysis_workflow_replay_when_history_present(name: str) -> None:
    history_path = HISTORIES / f"{name}.json"
    if not history_path.is_file():
        pytest.skip(f"VideoAnalysis history fixture missing: {history_path.name}")

    from temporalio.client import WorkflowHistory
    from temporalio.contrib.pydantic import pydantic_data_converter
    from temporalio.worker import Replayer

    from src.infra.temporal.workflows.video_analysis import VideoAnalysisWorkflow

    history = WorkflowHistory.from_json("video-analysis-replay", history_path.read_text(encoding="utf-8"))
    await Replayer(workflows=[VideoAnalysisWorkflow], data_converter=pydantic_data_converter).replay_workflow(history)
