from typing import Protocol

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from ddf.application.storage import ObjectStorage, read_bytes

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResultRef, InferenceScope, InferenceTarget, StoredInferenceResponse
from src.application.inference.execution import execute_direct_inference
from src.application.inference.recovery import InferenceEnvelopeStore
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .analyzer import ImageAnalyzer
from .dtos import VisionExecution, VisionResult, VisionSpec
from .prompts import resolve_system_prompt

VISION_INFERENCE_STEP = "analyze"
MAX_VISION_RESULT_BYTES = 512 * 1024


class ImagePreparer(Protocol):
    async def prepare(self, content: bytes, /, *, max_side: int) -> PreparedImage: ...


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
) -> InferenceResultRef:
    spec = VisionSpec.model_validate(job.spec)
    execution = VisionExecution.model_validate(job.execution)
    system_prompt = resolve_system_prompt(execution.prompt_version)

    target = InferenceTarget(
        job_id=job.id,
        step=VISION_INFERENCE_STEP,
        model=execution.model,
        source_key=source_key,
    )
    envelope_store = InferenceEnvelopeStore[VisionResult](
        storage,
        envelope_type=StoredInferenceResponse[VisionResult],
        max_bytes=MAX_VISION_RESULT_BYTES,
    )

    @asynccontextmanager
    async def prepare() -> AsyncIterator[PreparedImage]:
        if job.status != ProcessingStatus.RUNNING:
            raise ProcessingNotRunningError(job.id)

        content = await read_bytes(storage, source_key, version_id=source_version_id, max_bytes=max_source_bytes)
        image = await preparer.prepare(content, max_side=execution.max_image_side)
        del content

        analyzer.validate(image, model=execution.model.id, language=spec.language)
        yield image

    return await execute_direct_inference(
        target,
        prepare=prepare,
        invoke=partial(
            analyzer.analyze,
            model=execution.model.id,
            system_prompt=system_prompt,
            prompt=execution.prompt,
            language=spec.language,
            max_output_tokens=execution.max_output_tokens,
        ),
        envelope_store=envelope_store,
        scope=scope,
    )
