"""Guarantees public events reach RabbitMQ as EventEnvelope and private events stay internal."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from ddf.application.outbox import OutboxConfig, save_events_to_outbox
from ddf.application.outbox.processor import OutboxProcessor
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from testcontainers.community.rabbitmq import RabbitMqContainer

import src.domain.assets.events  # registers event types for outbox deserialize
from src.domain.assets.events import AssetDeletionRequested, AssetReady
from src.infra.brokers import rabbit_publisher_scope
from src.infra.outbox import OUTBOX_CHANNEL
from tests.integration.helpers import count_pending_outbox
from tests.support.rabbit import bound_media_queue, read_envelope, read_message

pytestmark = pytest.mark.integration


def _apply_rabbit_env(container: RabbitMqContainer) -> str:
    host = container.get_container_host_ip()
    port = str(container.get_exposed_port(5672))
    os.environ["RABBIT_HOST"] = host
    os.environ["RABBIT_PORT"] = port
    os.environ["RABBIT_USERNAME"] = container.username
    os.environ["RABBIT_PASSWORD"] = container.password
    os.environ["RABBIT_EXCHANGE"] = "dios.events"
    os.environ["RABBIT_PRODUCER"] = "dio.media.srv"
    return f"amqp://{container.username}:{container.password}@{host}:{port}/"


@pytest.mark.asyncio
async def test_public_event_is_published_as_envelope(
    rabbitmq_container: RabbitMqContainer,
) -> None:
    amqp_url = _apply_rabbit_env(rabbitmq_container)
    event = AssetReady(
        asset_id=uuid4(),
        namespace="default",
        origin="uploaded",
        occurred_on=datetime.now(UTC),
    )

    async with bound_media_queue(amqp_url, exchange_name="dios.events") as queue:
        async with rabbit_publisher_scope(persist=True) as publish:
            await publish([event])
        envelope, routing_key = await read_message(queue)

    assert routing_key == "media.asset.ready.v1"
    assert envelope["event_type"] == "media.asset.ready"
    assert envelope["producer"] == "dio.media.srv"
    assert envelope["event_id"] == str(event.event_id)
    assert envelope["payload"]["asset_id"] == str(event.asset_id)
    assert envelope["payload"]["namespace"] == "default"
    assert envelope["payload"]["origin"] == "uploaded"
    assert "key" not in envelope["payload"]
    assert "blob" not in envelope["payload"]


@pytest.mark.asyncio
async def test_private_event_is_not_published_to_rabbit(
    rabbitmq_container: RabbitMqContainer,
) -> None:
    amqp_url = _apply_rabbit_env(rabbitmq_container)
    event = AssetDeletionRequested(asset_id=uuid4(), occurred_on=datetime.now(UTC))

    async with bound_media_queue(amqp_url, exchange_name="dios.events") as queue:
        async with rabbit_publisher_scope(persist=True) as publish:
            await publish([event])
        message = await queue.get(timeout=1.0, fail=False)

    assert message is None


@pytest.mark.asyncio
async def test_outbox_public_event_is_processed_after_rabbit_publish(
    database: async_sessionmaker[AsyncSession],
    rabbitmq_container: RabbitMqContainer,
) -> None:
    amqp_url = _apply_rabbit_env(rabbitmq_container)

    event = AssetReady(
        asset_id=uuid4(),
        namespace="meetings",
        origin="generated",
        occurred_on=datetime.now(UTC),
    )

    class _AssetEvents:
        def collect_events(self):
            yield event

    async with database() as session:
        await save_events_to_outbox(SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL), _AssetEvents())
        await session.commit()

    async with bound_media_queue(amqp_url, exchange_name="dios.events") as queue:
        async with rabbit_publisher_scope(persist=True) as publish, database() as session:
            processor = OutboxProcessor(
                uow=session,
                outbox_store=SqlAlchemyOutboxStore(session),
                publisher=publish,
                config=OutboxConfig(),
            )
            processed = await processor.process()
        envelope = await read_envelope(queue)

    assert processed == 1
    assert envelope["payload"]["origin"] == "generated"
    assert await count_pending_outbox(database) == 0


@pytest.mark.asyncio
async def test_outbox_keeps_public_event_pending_when_publisher_fails(
    database: async_sessionmaker[AsyncSession],
) -> None:
    event = AssetReady(
        asset_id=uuid4(),
        namespace="default",
        origin="uploaded",
        occurred_on=datetime.now(UTC),
    )

    class _AssetEvents:
        def collect_events(self):
            yield event

    async with database() as session:
        await save_events_to_outbox(SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL), _AssetEvents())
        await session.commit()

    async def _failing_publisher(events) -> None:
        raise RuntimeError("broker unavailable")

    async with database() as session:
        processor = OutboxProcessor(
            uow=session,
            outbox_store=SqlAlchemyOutboxStore(session),
            publisher=_failing_publisher,
            config=OutboxConfig(),
        )
        await processor.process()

    assert await count_pending_outbox(database) == 1
    async with database() as session:
        processed = await session.execute(
            text("SELECT processed_at FROM outbox_messages WHERE type_ = 'media.asset.ready'"),
        )
        assert processed.scalar_one() is None
