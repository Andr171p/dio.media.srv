from datetime import timedelta

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from src.application.uploads.consts import MAX_EXPIRATION_BATCH_SIZE
    from src.infra.temporal.contracts import ExpirationInput
    from src.infra.temporal.names import ActivityName
    from src.infra.temporal.policies import PERSISTENCE_RETRY
    from src.infra.temporal.queues import CORE_QUEUE


@workflow.defn(name="media.upload.expiration")
class ExpireUploadsWorkflow:
    @workflow.run
    async def run(self, request: ExpirationInput) -> None:
        if not 1 <= request.batch_size <= MAX_EXPIRATION_BATCH_SIZE:
            raise ValueError("Invalid batch size.")

        if request.max_batches <= 0:
            raise ValueError("Invalid batch count.")

        for _ in range(request.max_batches):
            processed = await workflow.execute_activity(
                ActivityName.EXPIRE_UPLOADS,
                request.batch_size,
                result_type=int,
                task_queue=CORE_QUEUE,
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=3),
                retry_policy=PERSISTENCE_RETRY,
            )

            if processed < request.batch_size:
                return


__all__ = ["ExpireUploadsWorkflow"]
