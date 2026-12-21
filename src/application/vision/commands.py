from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from ddf.application.storage import ObjectStorage, StoredObjectRef

from src.application.images.dtos import PreparedImage, RawImageSource
from src.application.images.preparation import ImagePreparer, load_prepared_image
from src.application.inference import InferenceResultRef, InferenceScope, InferenceTarget, StoredInferenceResponse
from src.application.inference.execution import execute_direct_inference
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .analyzer import ImageAnalyzer
from .dtos import VisionExecution, VisionResult, VisionSpec, VisionTask, build_vision_task
from .prompts import resolve_system_prompt

VISION_INFERENCE_STEP = "analyze"
MAX_VISION_RESULT_BYTES = 512 * 1024


async def execute_vision(
    task: VisionTask,
    *,
    analyzer: ImageAnalyzer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> InferenceResultRef:
    """Переиспользуемый capability-вызов Vision."""

    system_prompt = resolve_system_prompt(task.prompt_version)
    envelope_store = InferenceEnvelopeStore[VisionResult](
        storage,
        envelope_type=StoredInferenceResponse[VisionResult],
        max_bytes=MAX_VISION_RESULT_BYTES,
    )

    @asynccontextmanager
    async def prepare() -> AsyncIterator[PreparedImage]:
        image = await load_prepared_image(task.source, storage=storage, preparer=preparer, max_side=task.max_image_side)
        analyzer.validate(image, model=task.target.model.id, language=task.language)
        yield image

    return await execute_direct_inference(
        task.target,
        prepare=prepare,
        execute=partial(
            analyzer.analyze,
            model=task.target.model.id,
            system_prompt=system_prompt,
            prompt=task.prompt,
            language=task.language,
            max_output_tokens=task.max_output_tokens,
        ),
        envelope_store=envelope_store,
        scope=scope,
    )


async def analyze_image(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    analyzer: ImageAnalyzer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int,
    attempt: int = 1,
) -> InferenceResultRef:
    """Команда для standalone-операции ProcessingJob(operation='vision')."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = VisionSpec.model_validate(job.spec)
    execution = VisionExecution.model_validate(job.execution)

    task = build_vision_task(
        target=InferenceTarget(
            job_id=job.id,
            step=VISION_INFERENCE_STEP,
            model=execution.model,
            source_key=source_key,
            attempt=attempt,
        ),
        source=RawImageSource(
            ref=StoredObjectRef(key=source_key, version_id=source_version_id),
            max_bytes=max_source_bytes,
        ),
        spec=spec,
        execution=execution,
    )
    return await execute_vision(task, analyzer=analyzer, preparer=preparer, storage=storage, scope=scope)


__all__ = ["MAX_VISION_RESULT_BYTES", "analyze_image", "execute_vision"]
