from datetime import timedelta

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from src.infra.temporal.contracts import (
        AcceptanceResult,
        ApplySecurityReportInput,
        FinalizationResult,
        IngestionFailure,
        IngestionInput,
        IngestionStage,
        ScanOutcome,
    )
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import PERSISTENCE_RETRY, SECURITY_RETRY, STORAGE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE, SECURITY_QUEUE, STORAGE_QUEUE


@workflow.defn(name="media.asset.ingestion")
class AssetIngestionWorkflow:
    @workflow.run
    async def run(self, request: IngestionInput) -> None:
        stage = IngestionStage.FINALIZATION

        try:
            finalized = await workflow.execute_activity(
                ActivityName.FINALIZE_UPLOAD,
                request,
                result_type=FinalizationResult,
                task_queue=STORAGE_QUEUE,
                start_to_close_timeout=timedelta(minutes=5),
                schedule_to_close_timeout=timedelta(minutes=30),
                heartbeat_timeout=timedelta(seconds=60),
                retry_policy=STORAGE_RETRY,
            )

            if finalized.upload is None:
                return

            stage = IngestionStage.ACCEPTANCE

            accepted = await workflow.execute_activity(
                ActivityName.ACCEPT_UPLOAD,
                finalized.upload,
                result_type=AcceptanceResult,
                task_queue=CORE_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=PERSISTENCE_RETRY,
            )

            if accepted.target is None:
                return

            stage = IngestionStage.SECURITY_SCAN

            scanned = await workflow.execute_activity(
                ActivityName.SCAN_ASSET,
                accepted.target,
                result_type=ScanOutcome,
                task_queue=SECURITY_QUEUE,
                start_to_close_timeout=timedelta(minutes=10),
                schedule_to_close_timeout=timedelta(hours=1),
                heartbeat_timeout=timedelta(seconds=30),
                retry_policy=SECURITY_RETRY,
            )

            if scanned.report is None:
                return

            stage = IngestionStage.PUBLICATION

            await workflow.execute_activity(
                ActivityName.APPLY_SECURITY_REPORT,
                ApplySecurityReportInput(asset_id=accepted.target.asset_id, report=scanned.report),
                task_queue=CORE_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=PERSISTENCE_RETRY,
            )

        except ActivityError as exc:
            if is_cancelled_exception(exc):
                raise

            cause = exc.cause
            error_type = cause.type if isinstance(cause, ApplicationError) and cause.type else "ActivityExecutionFailed"

            await workflow.execute_activity(
                ActivityName.RECORD_INGESTION_FAILURE,
                IngestionFailure(upload_id=request.upload_id, stage=stage, error_type=error_type),
                task_queue=CORE_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=PERSISTENCE_RETRY,
            )

            raise


__all__ = ["AssetIngestionWorkflow"]
