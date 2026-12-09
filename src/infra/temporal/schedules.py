from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
)

from src.application.uploads import ExpirationConfig

from .contracts import ExpirationInput
from .queues import CORE_QUEUE
from .workflows import ExpireUploadsWorkflow

EXPIRATION_SCHEDULE_ID = "media:uploads:expiration"

expiration_config = ExpirationConfig()


async def create_expiration_schedule(client: Client) -> None:
    await client.create_schedule(
        EXPIRATION_SCHEDULE_ID,
        Schedule(
            action=ScheduleActionStartWorkflow(
                ExpireUploadsWorkflow.run,
                ExpirationInput(
                    batch_size=expiration_config.batch_size,
                    max_batches=expiration_config.max_batches,
                ),
                id="media:uploads:expiration",
                task_queue=CORE_QUEUE,
                execution_timeout=timedelta(minutes=15),
            ),
            spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=expiration_config.schedule_interval)]),
            policy=SchedulePolicy(
                overlap=ScheduleOverlapPolicy.SKIP,
                catchup_window=timedelta(minutes=5),
                pause_on_failure=False,
            ),
        ),
    )
