from typing import Any

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from ddf.application.events import EventPublisher
from ddf.infra.brokers.rabbit import RabbitConfig, create_rabbit_publisher
from faststream.rabbit import RabbitBroker


def _allow_unbound_publish(broker: RabbitBroker) -> RabbitBroker:
    """Topic fan-out: unbound routing keys must not fail the producer."""

    original_publish = broker.publish

    async def publish(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("mandatory", False)
        return await original_publish(*args, **kwargs)

    broker.publish = publish  # type: ignore[method-assign]
    return broker


def build_rabbit_publisher(
    broker: RabbitBroker,
    config: RabbitConfig,
    *,
    persist: bool,
    use_concurrent: bool = False,
    max_concurrent: int | None = None,
) -> EventPublisher:
    return create_rabbit_publisher(
        _allow_unbound_publish(broker),
        config,
        persist=persist,
        use_concurrent=use_concurrent,
        max_concurrent=max_concurrent,
    )


@asynccontextmanager
async def rabbit_publisher_scope(
    *,
    persist: bool,
    use_concurrent: bool = False,
    max_concurrent: int | None = None,
) -> AsyncIterator[EventPublisher]:
    config = RabbitConfig()
    broker = RabbitBroker(config.uri)
    async with broker:
        yield build_rabbit_publisher(
            broker,
            config,
            persist=persist,
            use_concurrent=use_concurrent,
            max_concurrent=max_concurrent,
        )


__all__ = ["build_rabbit_publisher", "rabbit_publisher_scope"]
