from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from ddf.application.storage import ObjectStorage, read_bytes

from src.application.imaging.dtos import PreparedImage
from src.application.imaging.preparation import ImagePreparer
from src.application.inference import InferenceResultRef, InferenceScope, InferenceTarget, StoredInferenceResponse
from src.application.inference.execution import execute_direct_inference
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import OcrExecution, OcrResult, OcrSpec
from .recognizer import OcrRecognizer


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
    spec = OcrSpec.model_validate(job.spec)
    execution = OcrExecution.model_validate(job.execution)

    target = InferenceTarget(
        job_id=job.id,
        step="recognize",
        model=execution.model,
        source_key=source_key,
        attempt=attempt,
    )

    envelope_store = InferenceEnvelopeStore[OcrResult](
        storage=storage,
        envelope_type=StoredInferenceResponse[OcrResult],
    )

    @asynccontextmanager
    async def prepare() -> AsyncIterator[PreparedImage]:
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        content = await read_bytes(storage, source_key, version_id=source_version_id, max_bytes=max_source_bytes)
        image = await preparer.prepare(content)
        del content

        recognizer.validate(image, model=execution.model.id, languages=spec.languages)

        yield image

    return await execute_direct_inference(
        target,
        prepare=prepare,
        invoke=partial(recognizer.recognize, model=execution.model.id, languages=spec.languages),
        envelope_store=envelope_store,
        scope=scope,
    )


__all__ = ["recognize_image"]
