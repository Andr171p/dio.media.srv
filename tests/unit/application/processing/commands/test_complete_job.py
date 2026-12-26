"""Guarantees complete_processing_job finalizes running jobs with validated artifacts."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from src.application.processing.commands import complete_processing_job
from src.application.processing.dtos import ProcessingResult
from src.application.processing.exceptions import ProcessingArtifactUnavailableError
from src.domain.assets import AssetOrigin, AssetRef, generated_asset_id
from src.domain.processing import ProcessingStatus
from tests.support.factories.assets import build_blob_ref, build_file_meta, build_ready_asset
from tests.support.factories.processing import make_processing_job
from tests.support.factories.security import build_security_report
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork

NOW = datetime(2026, 3, 1, tzinfo=UTC)
ARTIFACT_TYPE = "transcript"


class UnitProcessingResult(ProcessingResult):
    ok: bool = True


def _ready_generated_artifact(*, job, artifact_type: str = ARTIFACT_TYPE):
    from src.domain.assets.logic import create_asset

    asset_id = generated_asset_id(job.id, artifact_type)
    meta = build_file_meta(filename="out.json", content_type="application/json")
    blob = build_blob_ref(key=f"generated/{artifact_type}")
    asset = create_asset(
        asset_id=asset_id,
        scope=job.scope,
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=job.id,
    )
    asset.mark_uploaded(meta=meta, blob=blob)
    report = build_security_report(blob=blob, scanned_at=NOW, signature_database_at=NOW, scanned_bytes=meta.size_bytes)
    asset.mark_ready(now=NOW, report=report)
    return asset


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_succeeds_running_job() -> None:
    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    artifact_asset = _ready_generated_artifact(job=job)
    artifact_ref = AssetRef(id=artifact_asset.id, type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source, artifact_asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    updated = await complete_processing_job(
        job.id,
        UnitProcessingResult(),
        (artifact_ref,),
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert updated.status is ProcessingStatus.SUCCEEDED
    assert "media.processing.job.succeeded" in outbox.event_types
    succeeded = next(message for message in outbox.messages if message.type == "media.processing.job.succeeded")
    assert isinstance(succeeded.payload, dict)
    assert succeeded.payload["asset_id"] == str(job.asset_id)
    assert succeeded.payload["namespace"] == job.scope.namespace
    assert succeeded.payload["operation"] == job.operation
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_rejects_missing_artifact() -> None:
    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    missing_ref = AssetRef(id=generated_asset_id(job.id, ARTIFACT_TYPE), type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingArtifactUnavailableError):
        await complete_processing_job(
            job.id,
            UnitProcessingResult(),
            (missing_ref,),
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_rejects_artifact_not_ready() -> None:
    from src.domain.assets.logic import create_asset

    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    asset_id = generated_asset_id(job.id, ARTIFACT_TYPE)
    meta = build_file_meta(filename="out.json", content_type="application/json")
    blob = build_blob_ref(key=f"generated/{ARTIFACT_TYPE}")
    artifact = create_asset(
        asset_id=asset_id,
        scope=job.scope,
        origin=AssetOrigin.GENERATED,
        generated_by_job_id=job.id,
    )
    artifact.mark_uploaded(meta=meta, blob=blob)
    artifact_ref = AssetRef(id=artifact.id, type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source, artifact])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingArtifactUnavailableError):
        await complete_processing_job(
            job.id,
            UnitProcessingResult(),
            (artifact_ref,),
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_rejects_wrong_generated_by_job_id() -> None:
    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    artifact_asset = _ready_generated_artifact(job=job)
    artifact_asset.generated_by_job_id = uuid4()
    artifact_ref = AssetRef(id=artifact_asset.id, type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source, artifact_asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingArtifactUnavailableError):
        await complete_processing_job(
            job.id,
            UnitProcessingResult(),
            (artifact_ref,),
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_rejects_artifact_from_other_scope() -> None:
    from tests.support.factories.processing import make_scope

    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    foreign_job = make_processing_job(
        asset=build_ready_asset(scope=make_scope()),
        status=ProcessingStatus.RUNNING,
    )
    artifact_asset = _ready_generated_artifact(job=foreign_job)
    artifact_ref = AssetRef(id=artifact_asset.id, type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source, artifact_asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingArtifactUnavailableError):
        await complete_processing_job(
            job.id,
            UnitProcessingResult(),
            (artifact_ref,),
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_rejects_uploaded_origin_artifact() -> None:
    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    uploaded_artifact = build_ready_asset(now=NOW)
    artifact_ref = AssetRef(id=uploaded_artifact.id, type=ARTIFACT_TYPE)

    asset_repo = FakeAssetRepository([source, uploaded_artifact])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingArtifactUnavailableError):
        await complete_processing_job(
            job.id,
            UnitProcessingResult(),
            (artifact_ref,),
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_complete_processing_job_idempotent_when_already_succeeded_and_artifact_gone() -> None:
    source = build_ready_asset()
    job = make_processing_job(asset=source, status=ProcessingStatus.RUNNING)
    artifact_asset = _ready_generated_artifact(job=job)
    artifact_ref = AssetRef(id=artifact_asset.id, type=ARTIFACT_TYPE)
    result = UnitProcessingResult()

    asset_repo = FakeAssetRepository([source, artifact_asset])
    job_repo = FakeProcessingJobRepository([job])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    succeeded = await complete_processing_job(
        job.id,
        result,
        (artifact_ref,),
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )
    assert succeeded.status is ProcessingStatus.SUCCEEDED

    asset_repo._assets.pop(artifact_asset.id, None)
    outbox.messages.clear()
    uow.commits = 0

    again = await complete_processing_job(
        job.id,
        result,
        (artifact_ref,),
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert again.status is ProcessingStatus.SUCCEEDED
    assert outbox.messages == []
    assert uow.commits == 0
