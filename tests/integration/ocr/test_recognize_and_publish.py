"""Интеграция OCR application path с FakeOcrRecognizer.

Проверяет сквозные инварианты INT-01/02/11/14/15 без платного провайдера.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.application.imaging.dtos import PreparedImage
from src.application.inference import ModelRef, StoredInferenceResponse
from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.exceptions import InferenceCallConflictError
from src.application.ocr.commands import recognize_image
from src.application.ocr.dtos import OcrExecution, OcrResult, OcrSpec
from src.application.ocr.publication import PublicationTransaction, finalize_ocr_result, publish_ocr
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.assets import generated_asset_id
from src.domain.processing import ProcessingStatus
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.inference import make_inference_scope
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.recognizers import FakeOcrRecognizer
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.storage import FakeObjectStorage
from tests.support.fakes.uow import FakeUnitOfWork

pytestmark = pytest.mark.integration

MODEL = ModelRef(provider="fake-ocr", id="model-a")
SOURCE_KEY = "assets/src/img.png"


class _Preparer:
    async def prepare(self, content: bytes) -> PreparedImage:
        del content
        return PreparedImage(content=b"png", mime_type="image/png", width=100, height=50)


def _running_job(**overrides):
    return make_processing_job(
        operation="ocr",
        status=ProcessingStatus.RUNNING,
        spec=OcrSpec().model_dump(mode="json"),
        execution=OcrExecution(model=MODEL).model_dump(mode="json"),
        **overrides,
    )


@pytest.mark.asyncio
async def test_int01_successful_ocr_persists_succeeded_call_and_checkpoint() -> None:
    job = _running_job()
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image"
    recognizer = FakeOcrRecognizer(text="DIOS 12345")
    scope, repository, _, _ = make_inference_scope()

    result = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=_Preparer(),
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    call = await repository.get(result.call_id)
    assert call is not None
    assert call.status is InferenceStatus.SUCCEEDED
    assert call.result_key is not None
    assert call.result_key in storage.objects
    assert recognizer.invocation_count == 1


@pytest.mark.asyncio
async def test_int02_repeated_command_invokes_recognizer_once() -> None:
    job = _running_job()
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image"
    recognizer = FakeOcrRecognizer()
    scope, _, _, _ = make_inference_scope()

    first = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=_Preparer(),
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )
    second = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=_Preparer(),
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    assert first.call_id == second.call_id
    assert recognizer.invocation_count == 1


@pytest.mark.asyncio
async def test_int15_execution_model_survives_config_change() -> None:
    fixed = ModelRef(provider="original", id="v1")
    job = make_processing_job(
        operation="ocr",
        status=ProcessingStatus.RUNNING,
        spec=OcrSpec().model_dump(mode="json"),
        execution=OcrExecution(model=fixed).model_dump(mode="json"),
    )
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image"
    recognizer = FakeOcrRecognizer()
    scope, repository, _, _ = make_inference_scope()

    result = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=_Preparer(),
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    call = await repository.get(result.call_id)
    assert call is not None
    assert call.provider == "original"
    assert call.model == "v1"
    assert recognizer.last_model == "v1"


@pytest.mark.asyncio
async def test_int11_finalize_rejects_call_from_another_job() -> None:
    job = _running_job()
    other = _running_job()
    now = datetime.now(UTC)
    call = InferenceCall(
        id=uuid4(),
        job_id=other.id,
        step="recognize",
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=InferenceStatus.SUCCEEDED,
        result_key="x",
        created_at=now,
        updated_at=now,
    )

    with pytest.raises(InferenceCallConflictError):
        await finalize_ocr_result(job, call, storage=FakeObjectStorage())


@pytest.mark.asyncio
async def test_finalize_writes_stable_ocr_result_key() -> None:
    job = _running_job()
    storage = FakeObjectStorage()
    now = datetime.now(UTC)
    call_id = uuid4()
    result = OcrResult(text="ok", width=10, height=10, lines=())
    result_key = f"processing/{job.id}/inference/{call_id}/response.json"
    call = InferenceCall(
        id=call_id,
        job_id=job.id,
        step="recognize",
        attempt=1,
        provider=MODEL.provider,
        model=MODEL.id,
        status=InferenceStatus.SUCCEEDED,
        result_key=result_key,
        created_at=now,
        updated_at=now,
    )
    storage.objects[result_key] = (
        StoredInferenceResponse[OcrResult](
            call_id=call_id,
            job_id=job.id,
            source_key=SOURCE_KEY,
            result=result,
        )
        .model_dump_json(by_alias=True)
        .encode()
    )

    object_key = await finalize_ocr_result(job, call, storage=storage)

    assert object_key == f"processing/{job.id}/result/ocr.json"
    assert OcrResult.model_validate_json(storage.objects[object_key]) == result


@pytest.mark.asyncio
async def test_int14_publish_blocked_when_job_not_running() -> None:
    job = make_processing_job(
        operation="ocr",
        status=ProcessingStatus.CANCELLED,
        spec=OcrSpec().model_dump(mode="json"),
        execution=OcrExecution(model=MODEL).model_dump(mode="json"),
    )
    asset_id = generated_asset_id(job.id, "ocr")
    job_repo = FakeProcessingJobRepository([job])
    asset_repo = FakeAssetRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    @asynccontextmanager
    async def scope():
        yield PublicationTransaction(
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )

    with pytest.raises(ProcessingNotRunningError):
        await publish_ocr(job.id, asset_id, storage=FakeObjectStorage(), scope=scope)
