"""Vision Temporal capability activities."""

from temporalio import activity

from src.application.inference import InferenceResultRef
from src.application.vision.commands import execute_vision
from src.application.vision.dtos import VisionTask
from src.infra.temporal.contracts import TaskOutcome, VisionBatch
from src.infra.temporal.dependencies.vision import get_vision_deps, inference_scope, session_factory
from src.infra.temporal.names import ActivityName

from ._batching import run_capability_batch
from ._progress import safe_report_capability_progress


@activity.defn(name=ActivityName.EXECUTE_VISION_BATCH)
async def execute_vision_batch(batch: VisionBatch) -> tuple[TaskOutcome, ...]:
    deps = get_vision_deps()
    total = len(batch.items)

    await safe_report_capability_progress(
        batch.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        force=True,
        completed=0,
        total=total,
    )

    async def _run_one(task: VisionTask) -> InferenceResultRef:
        return await execute_vision(
            task,
            analyzer=deps.analyzer,
            preparer=deps.image_preparer,
            storage=deps.storage,
            scope=inference_scope,
        )

    async def _on_progress(completed: int, batch_total: int) -> None:
        await safe_report_capability_progress(
            batch.job_id,
            reporter=deps.progress,
            session_factory=session_factory,
            force=False,
            completed=completed,
            total=batch_total,
        )

    return await run_capability_batch(
        batch.tasks(),
        get_step=lambda t: t.target.step,
        execute_one=_run_one,
        on_progress=_on_progress,
    )
