"""Гарантии recognize_image: model/languages из job, validate до inference, один вызов.

Счётчик FakeOcrRecognizer — архитектурный инвариант отсутствия повторного платного вызова.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from src.application.imaging.dtos import PreparedImage
from src.application.inference import ModelRef
from src.application.inference.calls import InferenceStatus
from src.application.ocr.commands import recognize_image
from src.application.ocr.dtos import OcrExecution, OcrSpec
from src.application.ocr.exceptions import UnsupportedOcrLanguageError
from src.application.processing.exceptions import ProcessingNotRunningError
from src.domain.processing import ProcessingStatus
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.inference import make_inference_scope
from tests.support.fakes.recognizers import FakeOcrRecognizer
from tests.support.fakes.storage import FakeObjectStorage

MODEL = ModelRef(provider="test-ocr", id="model-x")
SOURCE_KEY = "assets/src/image.png"
SOURCE_VERSION = "ver-42"


class _FakePreparer:
    def __init__(self, image: PreparedImage | None = None) -> None:
        self.image = image or PreparedImage(content=b"png", mime_type="image/png", width=10, height=20)
        self.calls = 0
        self.last_content: bytes | None = None

    async def prepare(self, content: bytes) -> PreparedImage:
        self.calls += 1
        self.last_content = content
        return self.image


def _running_ocr_job(*, languages: tuple[str, ...] = ("en", "ru")):
    return make_processing_job(
        operation="ocr",
        status=ProcessingStatus.RUNNING,
        spec=OcrSpec(languages=languages).model_dump(mode="json"),
        execution=OcrExecution(model=MODEL).model_dump(mode="json"),
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognize_image_uses_model_and_languages_from_job() -> None:
    job = _running_ocr_job(languages=("ru",))
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image-bytes"
    storage.versions[SOURCE_KEY] = SOURCE_VERSION
    recognizer = FakeOcrRecognizer(text="ok")
    preparer = _FakePreparer()
    scope, repository, _, _ = make_inference_scope()

    result = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=SOURCE_VERSION,
        recognizer=recognizer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    call = await repository.get(result.call_id)
    assert call is not None
    assert call.status is InferenceStatus.SUCCEEDED
    assert call.model == MODEL.id
    assert call.provider == MODEL.provider
    assert recognizer.invocation_count == 1
    assert recognizer.last_model == MODEL.id
    assert recognizer.last_languages == ("ru",)
    assert call.result_key is not None
    assert call.usage is not None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_validation_runs_before_inference_and_blocks_paid_call() -> None:
    job = _running_ocr_job()
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image-bytes"
    recognizer = FakeOcrRecognizer(validation_error=UnsupportedOcrLanguageError("bad lang"))
    preparer = _FakePreparer()
    scope, repository, _, _ = make_inference_scope()

    with pytest.raises(UnsupportedOcrLanguageError):
        await recognize_image(
            job,
            source_key=SOURCE_KEY,
            source_version_id=None,
            recognizer=recognizer,
            preparer=preparer,
            storage=storage,
            scope=scope,
            max_source_bytes=1024,
        )

    assert recognizer.validate_calls == 1
    assert recognizer.invocation_count == 0
    assert await repository.list_by_job(job.id) == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_non_running_job_blocks_new_inference() -> None:
    job = make_processing_job(
        operation="ocr",
        status=ProcessingStatus.PENDING,
        spec=OcrSpec().model_dump(mode="json"),
        execution=OcrExecution(model=MODEL).model_dump(mode="json"),
    )
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image-bytes"
    recognizer = FakeOcrRecognizer()
    scope, repository, _, _ = make_inference_scope()

    with pytest.raises(ProcessingNotRunningError):
        await recognize_image(
            job,
            source_key=SOURCE_KEY,
            source_version_id=None,
            recognizer=recognizer,
            preparer=_FakePreparer(),
            storage=storage,
            scope=scope,
            max_source_bytes=1024,
        )

    assert recognizer.invocation_count == 0
    assert await repository.list_by_job(job.id) == ()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_recognize_image_reads_source_version() -> None:
    job = _running_ocr_job()
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"versioned-bytes"
    storage.versions[SOURCE_KEY] = SOURCE_VERSION
    recognizer = FakeOcrRecognizer()
    preparer = _FakePreparer()
    scope, _, _, _ = make_inference_scope()

    await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=SOURCE_VERSION,
        recognizer=recognizer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    assert preparer.last_content == b"versioned-bytes"
    assert storage.download_calls == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_repeated_recognize_reuses_checkpoint_without_second_paid_call() -> None:
    job = _running_ocr_job()
    storage = FakeObjectStorage()
    storage.objects[SOURCE_KEY] = b"image-bytes"
    recognizer = FakeOcrRecognizer(text="once")
    preparer = _FakePreparer()
    scope, repository, _, _ = make_inference_scope()

    first = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )
    second = await recognize_image(
        job,
        source_key=SOURCE_KEY,
        source_version_id=None,
        recognizer=recognizer,
        preparer=preparer,
        storage=storage,
        scope=scope,
        max_source_bytes=1024,
    )

    assert first.call_id == second.call_id
    assert recognizer.invocation_count == 1
    call = await repository.get(first.call_id)
    assert call is not None
    assert call.status is InferenceStatus.SUCCEEDED
