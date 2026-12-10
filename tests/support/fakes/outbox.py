from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4


@dataclass(frozen=True, slots=True)
class FakeOutboxMessage:
    id: UUID
    type: str
    occurred_on: datetime
    payload: object


class FakeOutboxStore:
    """Collects outbox messages without persistence."""

    def __init__(self) -> None:
        self.messages: list[FakeOutboxMessage] = []
        self.fail_on_save = False

    async def save_all(self, messages: Sequence[object]) -> None:
        if self.fail_on_save:
            raise RuntimeError("Outbox save failed")

        for message in messages:
            self.messages.append(
                FakeOutboxMessage(
                    id=getattr(message, "id", uuid4()),
                    type=getattr(message, "type"),
                    occurred_on=getattr(message, "occurred_on"),
                    payload=getattr(message, "payload", None),
                )
            )

    async def acquire(self, *, limit: int) -> tuple[object, ...]:
        return tuple(self.messages[:limit])

    @property
    def event_types(self) -> list[str]:
        return [message.type for message in self.messages]
