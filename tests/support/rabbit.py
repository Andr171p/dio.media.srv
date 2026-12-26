from __future__ import annotations

from typing import Any

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aio_pika


@asynccontextmanager
async def bound_media_queue(amqp_url: str, *, exchange_name: str) -> AsyncIterator[aio_pika.abc.AbstractQueue]:
    connection = await aio_pika.connect_robust(amqp_url)
    try:
        channel = await connection.channel()
        exchange = await channel.declare_exchange(exchange_name, aio_pika.ExchangeType.TOPIC, durable=True)
        queue = await channel.declare_queue(exclusive=True, auto_delete=True)
        await queue.bind(exchange, routing_key="media.#")
        yield queue
    finally:
        await connection.close()


async def read_message(
    queue: aio_pika.abc.AbstractQueue,
    *,
    timeout: float = 10.0,
) -> tuple[dict[str, Any], str]:
    message = await queue.get(timeout=timeout, fail=False)
    if message is None:
        raise TimeoutError("No RabbitMQ message received")
    async with message.process():
        payload = json.loads(message.body.decode())
        if not isinstance(payload, dict):
            raise TypeError("Event envelope must be a JSON object")
        return payload, message.routing_key or ""


async def read_envelope(queue: aio_pika.abc.AbstractQueue, *, timeout: float = 10.0) -> dict[str, Any]:
    envelope, _routing_key = await read_message(queue, timeout=timeout)
    return envelope
