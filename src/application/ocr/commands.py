from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from ddf.application.storage import ObjectStorage, StoredObjectRef

from src.application.imaging.dtos import PreparedImage, RawImageSource
from src.application.imaging.preparation import ImagePreparer, load_prepared_image
from src.application.inference import InferenceResultRef, InferenceScope, InferenceTarget, StoredInferenceResponse
from src.application.inference.execution import execute_direct_inference
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import OcrExecution, OcrResult, OcrSpec, OcrTask
from .recognizer import OcrRecognizer

OCR_INFERENCE_STEP = "recognize"


async def execute_ocr(
    task: OcrTask,
    recognizer: OcrRecognizer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> InferenceResultRef:
    """Переиспользуемый capability-вызов OCR (не зависит от ``ProcessingJob``)."""

    envelope_store = InferenceEnvelopeStore[OcrResult](storage, envelope_type=StoredInferenceResponse[OcrResult])

    @asynccontextmanager
    async def prepare() -> AsyncIterator[PreparedImage]:
        image = await load_prepared_image(task.source, storage=storage, preparer=preparer)
        recognizer.validate(image, model=task.target.model.id, languages=task.languages)
        yield image

    return await execute_direct_inference(
        task.target,
        prepare=prepare,
        execute=partial(recognizer.recognize, model=task.target.model.id, languages=task.languages),
        envelope_store=envelope_store,
        scope=scope,
    )


async def recognize_image(
    job: ProcessingJob,
    *,
    source_key: str,
    source_version_id: str | None,
    recognizer: OcrRecognizer,
    preparer: ImagePreparer,
    storage: ObjectStorage,
    scope: InferenceScope,
    max_source_bytes: int | None,
    attempt: int = 1,
) -> InferenceResultRef:
    """Команда для standalone-операции ``ProcessingJob(operation='ocr')```."""

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = OcrSpec.model_validate(job.spec)
    execution = OcrExecution.model_validate(job.execution)

    task = OcrTask(
        target=InferenceTarget(
            job_id=job.id,
            step=OCR_INFERENCE_STEP,
            model=execution.model,
            source_key=source_key,
            attempt=attempt,
        ),
        source=RawImageSource(
            ref=StoredObjectRef(key=source_key, version_id=source_version_id),
            max_bytes=max_source_bytes,
        ),
        languages=spec.languages,
    )
    return await execute_ocr(task, recognizer=recognizer, preparer=preparer, storage=storage, scope=scope)


__all__ = ["execute_ocr", "recognize_image"]
