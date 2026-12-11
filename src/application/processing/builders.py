from src.domain.processing import ProcessingJob, ProcessingStatus

from .dtos import ProcessingJobResponse


def build_processing_job_response(job: ProcessingJob) -> ProcessingJobResponse:
    succeeded = job.status == ProcessingStatus.SUCCEEDED

    return ProcessingJobResponse(
        id=job.id,
        asset_id=job.asset_id,
        operation=job.operation,
        status=job.status,
        schema_version=job.schema_version,
        result_version=job.result_version,
        spec=job.spec,
        result=job.result if succeeded else None,
        artifacts=(
            tuple(ProcessingJobResponse.AssetRefResponse.model_validate(artifact) for artifact in job.artifacts)
            if succeeded
            else ()
        ),
        failure_code=job.failure.code if job.failure is not None else None,
        created_at=job.created_at,
        updated_at=job.updated_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        cancellation_requested_at=job.cancellation_requested_at,
    )
