from functools import partial
from uuid import UUID

from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.ocr import commands
from src.application.ocr.dtos import OcrExecution
from src.application.ocr.recognizer import OcrRecognizer
from src.infra.temporal.activities.utils import heartbeat_every
from src.infra.temporal.dependencies.ocr import get_ocr_deps, image_preparer, inference_scope, session_factory, storage
from src.infra.temporal.errors import handle_provider_errors
from src.infra.temporal.names import ActivityName

from ._helpers import load_call, load_job, load_source_blob

_load_job = partial(
    load_job,
    get_deps=get_ocr_deps,
    session_factory=session_factory,
    expected_operation="ocr",
)

_load_source = partial(load_source_blob, get_deps=get_ocr_deps, session_factory=session_factory)

_load_call = partial(load_call, session_factory=session_factory)


def _resolve_recognizer(provider: str) -> OcrRecognizer:
    deps = get_ocr_deps()

    if (recognizer := deps.recognizers.get(provider)) is None:
        raise ApplicationError(
            f"OCR provider unavailable: {provider}",
            type="OcrProviderUnavailable",
            non_retryable=True,
        )

    return recognizer


@activity.defn(name=ActivityName.RECOGNIZE_IMAGE)
async def recognize_image(job_id: UUID, attempt: int = 1) -> UUID:
    deps = get_ocr_deps()

    async with heartbeat_every():
        job = await _load_job(job_id)
        blob = await _load_source(job)

        execution = OcrExecution.model_validate(job.execution)

        recognizer = _resolve_recognizer(execution.model.provider)

        with handle_provider_errors():
            result = await commands.recognize_image(
                job,
                source_key=blob.key,
                source_version_id=blob.version_id,
                recognizer=recognizer,
                preparer=image_preparer,
                storage=storage,
                scope=inference_scope,
                max_source_bytes=deps.processing.config.max_source_size_bytes,
                attempt=attempt,
            )

        return result.call_id
