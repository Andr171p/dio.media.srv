from typing import Protocol

from dataclasses import dataclass
from uuid import UUID

from .calls import InferenceCall


@dataclass(frozen=True, slots=True)
class InferenceReservation:
    """Результат атомарной резервации попытки inference."""

    call: InferenceCall
    acquired: bool


class InferenceCallRepository(Protocol):
    async def get(self, call_id: UUID) -> InferenceCall | None: ...

    async def find(self, *, job_id: UUID, step: str, attempt: int) -> InferenceCall | None: ...

    async def reserve(self, call: InferenceCall) -> InferenceReservation:
        """Создаёт попытку или возвращает существующую."""

    async def update_versioned(self, call: InferenceCall, *, expected_revision: int) -> bool:
        """Обновляет запись только при совпадении revision."""

    async def list_by_job(self, job_id: UUID) -> tuple[InferenceCall, ...]: ...
