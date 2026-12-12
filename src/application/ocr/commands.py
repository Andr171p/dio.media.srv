from uuid import UUID

from ddf.application.storage import ObjectStorage, local_object, read_bytes

from src.application.imaging.preparation import ImagePreparer
from src.application.inference import InferenceCall, InferenceScope, InferenceStatus, commands
from src.application.inference.keys import build_inference_result_key
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import OcrExecution, OcrRecoveryEnvelope, OcrSpec, RecognitionTarget
from .exceptions import (
    OcrInferenceRecoveryRequiredError,
    UnsupportedOcrConfigurationError,
    UnsupportedOcrInputError,
    UnsupportedOcrLanguageError,
)
from .recognizer import OcrRecognizer

OCR_INFERENCE_STEP = "recognize"


async def _complete_inference(
    call_id: UUID,
    *,
    result_key: str,
    envelope: OcrRecoveryEnvelope,
    scope: InferenceScope,
) -> None:
    async with scope() as tx:
        await commands.complete_inference_call(
            call_id,
            result_key=result_key,
            provider_request_id=envelope.provider_request_id,
            usage=envelope.usage,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def _fail_inference(call_id: UUID, *, failure_code: str, scope: InferenceScope) -> None:
    async with scope() as tx:
        await commands.fail_inference_call(
            call_id,
            failure_code=failure_code,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def _mark_inference_unknown(call_id: UUID, *, scope: InferenceScope) -> None:
    async with scope() as tx:
        await commands.mark_inference_unknown(
            call_id,
            repository=tx.repository,
            publish_usage=tx.publish_usage,
            uow=tx.uow,
        )


async def _handle_provider_failure(call_id: UUID, error: ProviderError, *, scope: InferenceScope) -> None:
    match error.error_type:
        case ProviderErrorType.UNKNOWN | ProviderErrorType.INVALID_RESPONSE:
            await _mark_inference_unknown(call_id, scope=scope)

        case ProviderErrorType.REJECTED | ProviderErrorType.UNAVAILABLE | ProviderErrorType.OPERATION_FAILED:
            await _fail_inference(call_id, failure_code=error.code or error.error_type.value, scope=scope)


async def _read_envelope(storage: ObjectStorage, key: str) -> OcrRecoveryEnvelope | None:
    """Чтение сохранённого результата OCR."""

    # noinspection PyBroadException
    try:
        data = await read_bytes(storage, key)
    except Exception:
        return None

    return OcrRecoveryEnvelope.model_validate_json(data)


def _validate_recovery_envelope(call: InferenceCall, envelope: OcrRecoveryEnvelope) -> None:
    if envelope.job_id != call.job_id or envelope.call_id != call.id or envelope.model != call.model:
        raise OcrInferenceRecoveryRequiredError("Recovery envelope does not match inference call")


async def _recover_inference(
    call: InferenceCall,
    *,
    result_key: str,
    storage: ObjectStorage,
    scope: InferenceScope,
) -> UUID:
    if call.status == InferenceStatus.SUCCEEDED:
        if call.result_key != result_key:
            raise OcrInferenceRecoveryRequiredError("Unexpected inference result key")

        return call.id

    if call.status == InferenceStatus.FAILED:
        raise OcrInferenceRecoveryRequiredError("Inference attempt has already failed")

    envelope = await _read_envelope(storage, result_key)
    # _validate_recovery_envelope(call, envelope)

    if call.status != InferenceStatus.RUNNING:
        raise OcrInferenceRecoveryRequiredError("Inference state requires reconciliation")

    await _complete_inference(call.id, result_key=result_key, envelope=envelope, scope=scope)

    return call.id


async def recognize_image(
    job: ProcessingJob,
    target: RecognitionTarget,
    *,
    storage: ObjectStorage,
    preparer: ImagePreparer,
    recognizer: OcrRecognizer,
    scope: InferenceScope,
    attempt: int = 1,
) -> UUID:
    """Подготовка изображения, резервирование ```InferenceCall``,
    распознавание, recovery checkpoint, завершение ``InferenceCall``.
    """

    if job.status != ProcessingStatus.RUNNING:
        raise ProcessingNotRunningError(job.id)

    spec = OcrSpec.model_validate(job.spec)
    execution = OcrExecution.model_validate(job.execution)

    async with local_object(storage, target.source_key, version_id=target.source_version_id) as image:
        content = image.read_bytes()
        prepared = await preparer.prepare(content)
        del content

        async with scope() as tx:
            reservation = await commands.reserve_inference_call(
                job.id,
                OCR_INFERENCE_STEP,
                execution.model,
                attempt=attempt,
                repository=tx.repository,
                publish_usage=tx.publish_usage,
                uow=tx.uow,
            )

        call = reservation.call
        result_key = build_inference_result_key(job.id, call.id)

        if not reservation.acquired:
            return await _recover_inference(call, result_key=result_key, storage=storage, scope=scope)

        try:
            response = await recognizer.recognize(prepared, model=execution.model.id, languages=spec.languages)

        except ProviderError as exc:
            await _handle_provider_failure(call.id, exc, scope=scope)
            raise

        except (UnsupportedOcrInputError, UnsupportedOcrLanguageError, UnsupportedOcrConfigurationError) as exc:
            await _fail_inference(call.id, failure_code=exc.error_code, scope=scope)
            raise

    envelope = OcrRecoveryEnvelope(
        job_id=job.id,
        call_id=call.id,
        source_key=target.source_key,
        model=execution.model.id,
        provider_request_id=response.provider_request_id,
        usage=response.usage,
        result=response.result,
    )
    await storage.upload_if_absent(
        envelope.model_dump_json(by_alias=True).encode("utf-8"),
        result_key,
        "application/json",
    )

    await _complete_inference(call.id, result_key=result_key, envelope=envelope, scope=scope)

    return call.id


__all__ = ["recognize_image"]
