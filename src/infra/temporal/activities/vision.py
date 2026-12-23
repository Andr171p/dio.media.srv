"""Vision Temporal capability activities."""

from temporalio import activity

from src.application.inference import InferenceResultRef
from src.application.vision.commands import execute_vision
from src.application.vision.dtos import VisionTask
from src.infra.temporal.contracts import TaskOutcome, VisionBatch
from src.infra.temporal.dependencies.vision import get_vision_deps, inference_scope
from src.infra.temporal.names import ActivityName

from ._batching import run_capability_batch


@activity.defn(name=ActivityName.EXECUTE_VISION_BATCH)
async def execute_vision_batch(batch: VisionBatch) -> tuple[TaskOutcome, ...]:
    deps = get_vision_deps()

    async def _run_one(task: VisionTask) -> InferenceResultRef:
        return await execute_vision(
            task,
            analyzer=deps.analyzer,
            preparer=deps.image_preparer,
            storage=deps.storage,
            scope=inference_scope,
        )

    return await run_capability_batch(batch.tasks(), get_step=lambda t: t.target.step, execute_one=_run_one)
