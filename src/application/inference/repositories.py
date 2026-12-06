from typing import Protocol

from uuid import UUID

from .calls import InferenceCall


class InferenceCallRepository(Protocol):
    async def get(self, call_id: UUID) -> InferenceCall | None: ...

    async def find(self, *, job_id: UUID, step: str, attempt: int) -> InferenceCall | None: ...

    async def create(self, call: InferenceCall) -> None: ...

    async def update(self, call: InferenceCall) -> None: ...

    async def list_by_job(self, job_id: UUID) -> tuple[InferenceCall, ...]: ...
