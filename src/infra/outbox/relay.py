import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from ddf.application.outbox import OutboxConfig, OutboxProcessor
from ddf.domain.events import Event
from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.outbox.sqlalchemy import PostgresOutboxListener, SqlAlchemyOutboxStore, run_postgres_notify_worker
from ddf.infra.outbox.worker import OutboxWorkerConfig

from src.domain.assets.events import AssetDeletionRequested
from src.domain.processing import ProcessingJobCancellationRequested, ProcessingJobCreated
from src.domain.uploads.events import UploadCompletionRequested
from src.infra.brokers import rabbit_publisher_scope
from src.infra.database.connection import create_database
from src.infra.outbox import OUTBOX_CHANNEL
from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.handlers import (
    handle_asset_deletion_requested,
    handle_processing_job_cancellation_requested,
    handle_processing_job_created,
    handle_upload_completion_requested,
)

logger = logging.getLogger(__name__)

_PUBLIC_PUBLISH_CONCURRENCY = 16


async def run_outbox_relay() -> None:
    pg_config = PostgresConfig()
    engine, sessionmaker = create_database(pg_config)

    temporal_config = TemporalConfig()
    temporal_client = await connect(temporal_config)

    try:
        async with rabbit_publisher_scope(
            persist=True,
            use_concurrent=True,
            max_concurrent=_PUBLIC_PUBLISH_CONCURRENCY,
        ) as publish_public_events:

            async def _publisher(events: Sequence[Event]) -> None:
                for event in events:
                    if isinstance(event, AssetDeletionRequested):
                        await handle_asset_deletion_requested(event, client=temporal_client)
                    elif isinstance(event, UploadCompletionRequested):
                        await handle_upload_completion_requested(event, client=temporal_client)
                    elif isinstance(event, ProcessingJobCreated):
                        await handle_processing_job_created(event, client=temporal_client)
                    elif isinstance(event, ProcessingJobCancellationRequested):
                        await handle_processing_job_cancellation_requested(event, client=temporal_client)
                await publish_public_events(events)

            @asynccontextmanager
            async def _processor_factory() -> AsyncIterator[OutboxProcessor]:
                async with sessionmaker() as session:
                    yield OutboxProcessor(
                        uow=session,
                        outbox_store=SqlAlchemyOutboxStore(session),
                        publisher=_publisher,
                        config=OutboxConfig(),
                    )

            logger.info("Outbox relay started")
            await run_postgres_notify_worker(
                _processor_factory,
                PostgresOutboxListener(engine, channel=OUTBOX_CHANNEL),
                OutboxWorkerConfig(),
            )
    finally:
        logger.info("Outbox relay shutdown")
        await engine.dispose()


__all__ = ["run_outbox_relay"]
