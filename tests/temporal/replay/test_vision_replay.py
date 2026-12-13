"""Replay recorded Vision workflows to catch changes incompatible with in-flight jobs."""

from pathlib import Path

import pytest
from temporalio.client import WorkflowHistory
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.worker import Replayer

from src.infra.temporal.workflows.vision import VisionWorkflow

pytestmark = [pytest.mark.integration, pytest.mark.replay]

HISTORIES = Path(__file__).resolve().parents[2] / "resources" / "temporal" / "histories" / "vision"


@pytest.mark.parametrize("scenario", ["success", "publication-retry", "cancelled"])
async def test_recorded_vision_history_replays(scenario: str) -> None:
    recorded = (HISTORIES / f"{scenario}.json").read_text(encoding="utf-8")
    history = WorkflowHistory.from_json(f"vision-replay-fixture-{scenario}", recorded)

    await Replayer(workflows=[VisionWorkflow], data_converter=pydantic_data_converter).replay_workflow(history)
