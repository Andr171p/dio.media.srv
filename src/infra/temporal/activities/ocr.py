"""OCR Temporal capability activities."""

from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.inference import InferenceResultRef
from src.application.ocr.commands import execute_ocr
from src.application.ocr.dtos import OcrTask
from src.infra.temporal.contracts import OcrBatch, TaskOutcome
from src.infra.temporal.dependencies.ocr import get_ocr_deps, inference_scope, session_factory
from src.infra.temporal.names import ActivityName

from ._batching import run_capability_batch
from ._progress import safe_report_capability_progress


@activity.defn(name=ActivityName.EXECUTE_OCR_BATCH)
async def execute_ocr_batch(batch: OcrBatch) -> tuple[TaskOutcome, ...]:
    deps = get_ocr_deps()
    total = len(batch.items)

    await safe_report_capability_progress(
        batch.job_id,
        reporter=deps.progress,
        session_factory=session_factory,
        force=True,
        completed=0,
        total=total,
    )

    async def _run_one(task: OcrTask) -> InferenceResultRef:
        provider = task.target.model.provider

        if (recognizer := deps.recognizers.get(provider)) is None:
            raise ApplicationError(
                f"OCR provider unavailable: {provider}",
                type="OcrProviderUnavailable",
                non_retryable=True,
            )

        return await execute_ocr(
            task,
            recognizer=recognizer,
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
