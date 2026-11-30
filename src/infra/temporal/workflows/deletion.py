from datetime import timedelta
from uuid import UUID

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.application.deletion import DeletionPlan
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import PERSISTENCE_RETRY, STORAGE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE, STORAGE_QUEUE


@workflow.defn(name="media.asset.deletion")
class AssetDeletionWorkflow:
    @workflow.run
    async def run(self, asset_id: UUID) -> None:
        plan = await workflow.execute_activity(
            ActivityName.PREPARE_DELETION,
            asset_id,
            result_type=DeletionPlan,
            task_queue=CORE_QUEUE,
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=5),
            retry_policy=PERSISTENCE_RETRY,
        )

        if plan.already_deleted:
            return

        delay = plan.cleanup_not_before - workflow.now()

        if delay > timedelta():
            await workflow.sleep(delay)

        await workflow.execute_activity(
            ActivityName.DELETE_OBJECTS,
            plan,
            task_queue=STORAGE_QUEUE,
            start_to_close_timeout=timedelta(minutes=5),
            schedule_to_close_timeout=timedelta(hours=1),
            heartbeat_timeout=timedelta(seconds=30),
            retry_policy=STORAGE_RETRY,
        )

        await workflow.execute_activity(
            ActivityName.COMPLETE_DELETION,
            asset_id,
            task_queue=CORE_QUEUE,
            start_to_close_timeout=timedelta(seconds=30),
            schedule_to_close_timeout=timedelta(minutes=5),
            retry_policy=PERSISTENCE_RETRY,
        )


__all__ = ["AssetDeletionWorkflow"]
