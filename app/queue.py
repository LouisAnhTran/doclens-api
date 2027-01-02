"""Publishes extraction jobs. The queues themselves are defined in doclens-infra."""

import asyncio
import json
import uuid

import aio_pika
from opentelemetry import propagate

from app.config import get_settings

EXCHANGE = "doclens"
ROUTING_KEY = "extraction.jobs"
TIMEOUT = 5


def build_message(job_id: uuid.UUID) -> dict:
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return {"version": 1, "job_id": str(job_id), "traceparent": carrier.get("traceparent")}


class Publisher:
    def __init__(self, url: str):
        self._url = url
        self._connection: aio_pika.abc.AbstractConnection | None = None
        self._channel: aio_pika.abc.AbstractChannel | None = None
        self._lock = asyncio.Lock()

    async def _open_channel(self) -> aio_pika.abc.AbstractChannel:
        async with self._lock:
            if self._connection is None or self._connection.is_closed:
                self._connection = await aio_pika.connect(self._url, timeout=TIMEOUT)
                self._channel = None
            if self._channel is None or self._channel.is_closed:
                self._channel = await self._connection.channel(
                    publisher_confirms=True, on_return_raises=True
                )
            return self._channel

    async def publish(self, job_id: uuid.UUID) -> None:
        """Returns only once RabbitMQ has confirmed the message reached a queue."""
        async with asyncio.timeout(TIMEOUT * 2):
            channel = await self._open_channel()
            exchange = await channel.get_exchange(EXCHANGE, ensure=False)
            await exchange.publish(
                aio_pika.Message(
                    json.dumps(build_message(job_id)).encode(),
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=ROUTING_KEY,
                mandatory=True,
                timeout=TIMEOUT,
            )

    async def check(self) -> None:
        async with asyncio.timeout(TIMEOUT):
            await self._open_channel()

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None


_publisher: Publisher | None = None


def get_publisher() -> Publisher:
    global _publisher
    if _publisher is None:
        _publisher = Publisher(get_settings().rabbitmq_url.get_secret_value())
    return _publisher
