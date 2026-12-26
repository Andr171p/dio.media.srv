from datetime import UTC, datetime
from uuid import UUID, uuid4

from src.domain.assets import Asset, AssetRef, AssetScope
from src.domain.processing import ProcessingJob, ProcessingStatus, logic
from src.domain.processing.types import JsonObject

from .assets import build_ready_asset

NOW = datetime(2026, 1, 1, tzinfo=UTC)
DEFAULT_FINGERPRINT = "test-fingerprint"
DEFAULT_OPERATION = "transcribe"


def make_processing_job(
    *,
    asset: Asset | None = None,
    operation: str = DEFAULT_OPERATION,
    status: ProcessingStatus = ProcessingStatus.PENDING,
    fingerprint: str = DEFAULT_FINGERPRINT,
    spec: JsonObject | None = None,
    execution: JsonObject | None = None,
    schema_version: int = 1,
    processor_version: str = "1",
    result_version: int = 1,
    now: datetime = NOW,
    register_created: bool = False,
) -> ProcessingJob:
    """Builds a ProcessingJob for lifecycle tests.

    When ``register_created`` is True, uses ``logic.create_processing_job`` so the
    ``ProcessingJobCreated`` event is registered. Otherwise constructs a bare
    aggregate without events (useful for transition matrices).
    """

    if asset is None:
        asset = build_ready_asset(now=now)

    if register_created:
        job = logic.create_processing_job(
            asset_id=asset.id,
            scope=asset.scope,
            operation=operation,
            schema_version=schema_version,
            spec=spec if spec is not None else {},
            execution=execution if execution is not None else {},
            fingerprint=fingerprint,
            processor_version=processor_version,
            result_version=result_version,
            now=now,
        )
    else:
        job = ProcessingJob(
            asset_id=asset.id,
            scope=asset.scope,
            operation=operation,
            schema_version=schema_version,
            spec=spec if spec is not None else {},
            execution=execution if execution is not None else {},
            fingerprint=fingerprint,
            processor_version=processor_version,
            result_version=result_version,
            status=ProcessingStatus.PENDING,
            created_at=now,
            updated_at=now,
        )

    if status == ProcessingStatus.PENDING:
        return job

    if (
        status
        in {
            ProcessingStatus.RUNNING,
            ProcessingStatus.SUCCEEDED,
            ProcessingStatus.FAILED,
            ProcessingStatus.CANCELLING,
            ProcessingStatus.CANCELLED,
        }
        and job.status == ProcessingStatus.PENDING
    ):
        job.start(now=now)
        list(job.collect_events())

    if status == ProcessingStatus.SUCCEEDED:
        job.complete(
            result={"ok": True},
            artifacts=(AssetRef(id=uuid4(), type="transcript"),),
            now=now,
        )
        list(job.collect_events())
    elif status == ProcessingStatus.FAILED:
        from src.domain.processing import ProcessingFailure

        job.fail(failure=ProcessingFailure(code="test_failure"), now=now)
        list(job.collect_events())
    elif status == ProcessingStatus.CANCELLING:
        job.request_cancellation(now=now)
        list(job.collect_events())
    elif status == ProcessingStatus.CANCELLED:
        if job.status == ProcessingStatus.RUNNING:
            job.request_cancellation(now=now)
            job.confirm_cancellation(now=now)
        else:
            job.request_cancellation(now=now)
        list(job.collect_events())

    return job


def make_asset_ref(*, asset_id: UUID | None = None, artifact_type: str = "transcript") -> AssetRef:
    return AssetRef(id=asset_id or uuid4(), type=artifact_type)


def make_scope(*, organization_id: UUID | None = None, namespace: str = "default") -> AssetScope:
    return AssetScope(organization_id=organization_id or uuid4(), namespace=namespace)
