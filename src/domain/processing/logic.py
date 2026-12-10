from datetime import datetime
from uuid import UUID

from src.domain.assets import AssetScope

from .events import ProcessingJobCreated
from .models import ProcessingJob
from .types import JsonObject, ProcessingStatus


def create_processing_job(
    *,
    asset_id: UUID,
    scope: AssetScope,
    operation: str,
    schema_version: int,
    spec: JsonObject,
    execution: JsonObject,
    fingerprint: str,
    processor_version: str,
    result_version: int,
    now: datetime,
) -> ProcessingJob:
    """Создаёт ``PENDING`` операцию на обработку и регистрирует ``ProcessingJobCreated``."""

    job = ProcessingJob(
        asset_id=asset_id,
        scope=scope,
        operation=operation,
        schema_version=schema_version,
        spec=spec,
        execution=execution,
        fingerprint=fingerprint,
        processor_version=processor_version,
        result_version=result_version,
        status=ProcessingStatus.PENDING,
        created_at=now,
        updated_at=now,
    )
    job.register_event(ProcessingJobCreated(job_id=job.id, operation=operation, occurred_on=now))
    return job


__all__ = ["create_processing_job"]
