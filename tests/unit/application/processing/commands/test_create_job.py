"""Guarantees create_processing_job validates input and persists a new pending job."""

from __future__ import annotations

from copy import deepcopy

import pytest
from ddf.application.exceptions import NotFoundError

from src.application.auth import PermissionDeniedError
from src.application.processing.commands import create_processing_job
from src.application.processing.config import ProcessingConfig
from src.application.processing.dtos import CreateProcessingJobDTO
from src.application.processing.exceptions import (
    ProcessingCancellationInProgressError,
    ProcessingDisabledError,
    ProcessingOperationDisabledError,
    ProcessingSourceUnavailableError,
    UnsupportedProcessingOperationError,
)
from src.application.processing.fingerprints import build_fingerprint
from src.application.processing.operations import resolve_operation
from src.domain.assets.types import AssetStatus
from src.domain.processing import ProcessingStatus
from tests.support.assertions.processing import assert_job_status
from tests.support.factories.assets import build_asset_scope, build_quarantined_asset, build_ready_asset
from tests.support.factories.auth import build_auth_user
from tests.support.factories.processing import make_processing_job
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork


def _fingerprint_for(asset, dto: CreateProcessingJobDTO) -> str:
    prepare = resolve_operation(dto.operation, dto.schema_version)
    request = prepare(asset, dto.params)
    spec = request.spec.model_dump(mode="json")
    execution = deepcopy(request.execution)
    return build_fingerprint(
        asset_id=asset.id,
        operation=dto.operation,
        spec=spec,
        schema_version=request.schema_version,
        processor_version=request.processor_version,
        result_version=request.result_version,
        execution=execution,
    )


def _auth_for_asset(asset) -> object:
    user = build_auth_user(
        user_id=asset.created_by,
        organization_id=asset.scope.organization_id,
    )
    return user


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_persists_pending_job(
    test_operation: str,
    processing_config,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    job = await create_processing_job(
        auth,
        asset.id,
        CreateProcessingJobDTO(operation=test_operation, params={"tag": "alpha"}),
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert job.status is ProcessingStatus.PENDING
    assert job.operation == test_operation
    assert uow.commits == 1
    assert "media.processing.job.created" in outbox.event_types


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_reuses_matching_fingerprint(
    test_operation: str,
    processing_config,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "reuse"})

    first = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    second = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert second.id == first.id
    assert len(job_repo.jobs) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_reuses_after_unique_constraint_race(
    test_operation: str,
    processing_config,
) -> None:
    """Concurrent create: unique violation after empty find_reusable → reuse winner."""

    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "race"})
    fingerprint = _fingerprint_for(asset, dto)

    winner = make_processing_job(
        asset=asset,
        operation=test_operation,
        fingerprint=fingerprint,
        status=ProcessingStatus.PENDING,
    )
    job_repo = FakeProcessingJobRepository([winner])
    asset_repo = FakeAssetRepository([asset])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    lookups = {"count": 0}
    original_find = job_repo.find_reusable

    async def find_reusable_miss_once(*, asset_id, fingerprint: str):
        lookups["count"] += 1
        if lookups["count"] == 1:
            return None
        return await original_find(asset_id=asset_id, fingerprint=fingerprint)

    job_repo.find_reusable = find_reusable_miss_once  # type: ignore[method-assign]

    job = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert job.id == winner.id
    assert len(job_repo.jobs) == 1
    assert uow.rollbacks >= 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_foreign_organization(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    foreign_auth = build_auth_user(organization_id=build_asset_scope().organization_id)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "deny"})

    with pytest.raises(PermissionDeniedError):
        await create_processing_job(
            foreign_auth,
            asset.id,
            dto,
            scope,
            config=processing_config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )

    assert job_repo.jobs == []
    assert outbox.messages == []
    assert uow.commits == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_asset_not_ready(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    scope = build_asset_scope()
    asset = build_quarantined_asset(scope=scope)
    assert asset.status is AssetStatus.QUARANTINED
    auth = _auth_for_asset(asset)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "not-ready"})

    with pytest.raises(ProcessingSourceUnavailableError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            scope,
            config=processing_config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )

    assert job_repo.jobs == []
    assert outbox.messages == []
    assert uow.commits == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_when_processing_disabled(
    test_operation: str,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    config = ProcessingConfig(enabled=False, enabled_operations=frozenset({test_operation}))
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "off"})

    with pytest.raises(ProcessingDisabledError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            scope,
            config=config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_disabled_operation(
    test_operation: str,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    config = ProcessingConfig(enabled=True, enabled_operations=frozenset())
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "disabled"})

    with pytest.raises(ProcessingOperationDisabledError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            scope,
            config=config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_unsupported_operation(
    test_operation: str,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    unregistered_operation = "unregistered_operation"
    config = ProcessingConfig(enabled=True, enabled_operations=frozenset({unregistered_operation}))
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=unregistered_operation, params={})

    with pytest.raises(UnsupportedProcessingOperationError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            scope,
            config=config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("status", [ProcessingStatus.RUNNING, ProcessingStatus.SUCCEEDED])
async def test_create_processing_job_reuses_non_failed_job_with_same_fingerprint(
    test_operation: str,
    processing_config: ProcessingConfig,
    status: ProcessingStatus,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "reuse-status"})
    fingerprint = _fingerprint_for(asset, dto)
    existing = make_processing_job(
        asset=asset,
        operation=test_operation,
        status=status,
        fingerprint=fingerprint,
    )
    assets = [asset]
    if status is ProcessingStatus.SUCCEEDED:
        for ref in existing.artifacts:
            assets.append(build_ready_asset(scope=scope, asset_id=ref.id))
    asset_repo = FakeAssetRepository(assets)
    job_repo = FakeProcessingJobRepository([existing])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    job = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert job.id == existing.id
    assert_job_status(job, status)
    assert len(job_repo.jobs) == 1
    assert outbox.messages == []
    assert uow.commits == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_skips_succeeded_when_artifacts_gone(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "dead-artifact"})
    fingerprint = _fingerprint_for(asset, dto)
    existing = make_processing_job(
        asset=asset,
        operation=test_operation,
        status=ProcessingStatus.SUCCEEDED,
        fingerprint=fingerprint,
    )
    # Artifact ids from existing are not seeded → not READY / missing.
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([existing])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    job = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert job.id != existing.id
    assert_job_status(job, ProcessingStatus.PENDING)
    assert len(job_repo.jobs) == 2



@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_does_not_reuse_failed_job(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "failed-new"})
    fingerprint = _fingerprint_for(asset, dto)
    failed = make_processing_job(
        asset=asset,
        operation=test_operation,
        status=ProcessingStatus.FAILED,
        fingerprint=fingerprint,
    )
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([failed])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    job = await create_processing_job(
        auth,
        asset.id,
        dto,
        scope,
        config=processing_config,
        asset_repository=asset_repo,
        job_repository=job_repo,
        outbox=outbox,
        uow=uow,
    )

    assert job.id != failed.id
    assert_job_status(job, ProcessingStatus.PENDING)
    assert len(job_repo.jobs) == 2
    assert "media.processing.job.created" in outbox.event_types


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_rejects_while_matching_job_is_cancelling(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    scope = build_asset_scope()
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "cancel"})
    fingerprint = _fingerprint_for(asset, dto)
    cancelling = make_processing_job(
        asset=asset,
        operation=test_operation,
        status=ProcessingStatus.CANCELLING,
        fingerprint=fingerprint,
    )
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository([cancelling])
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()

    with pytest.raises(ProcessingCancellationInProgressError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            scope,
            config=processing_config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_create_processing_job_scope_mismatch_yields_not_found(
    test_operation: str,
    processing_config: ProcessingConfig,
) -> None:
    from src.domain.assets.vo import AssetScope

    scope = build_asset_scope()
    other_scope = AssetScope(organization_id=scope.organization_id, namespace="other-namespace")
    asset = build_ready_asset(scope=scope)
    auth = _auth_for_asset(asset)
    asset_repo = FakeAssetRepository([asset])
    job_repo = FakeProcessingJobRepository()
    outbox = FakeOutboxStore()
    uow = FakeUnitOfWork()
    dto = CreateProcessingJobDTO(operation=test_operation, params={"tag": "scope"})

    with pytest.raises(NotFoundError):
        await create_processing_job(
            auth,
            asset.id,
            dto,
            other_scope,
            config=processing_config,
            asset_repository=asset_repo,
            job_repository=job_repo,
            outbox=outbox,
            uow=uow,
        )