from datetime import timedelta

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import PERSISTENCE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE


_PRESSED_LIMIT = 100


@workflow.defn(name="media.upload.expiration")
class ExpireUploadsWorkflow:
    @workflow.run
    async def run(self) -> None:
        for _ in range(20):
            processed = await workflow.execute_activity(
                ActivityName.EXPIRE_UPLOADS,
                100,
                result_type=int,
                task_queue=CORE_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=5),
                retry_policy=PERSISTENCE_RETRY,
            )

            if processed < _PRESSED_LIMIT:
                return


__all__ = ["ExpireUploadsWorkflow"]
