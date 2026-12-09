from typing import Any, cast

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.inference.calls import InferenceCall, InferenceStatus
from src.application.inference.repositories import InferenceReservation
from src.application.inference.usage import Usage
from src.infra.database.models import InferenceCallOrm


class InferenceCallMapper:
    # noinspection PyMethodMayBeStatic
    def to_row(self, call: InferenceCall, *, deleted_at: datetime | None = None) -> dict[str, Any]:
        return {
            "id": call.id,
            "created_at": call.created_at,
            "updated_at": call.updated_at,
            "deleted_at": deleted_at,
            "job_id": call.job_id,
            "step": call.step,
            "attempt": call.attempt,
            "provider": call.provider,
            "model": call.model,
            "actual_model": call.actual_model,
            "status": call.status.value,
            "provider_request_id": call.provider_request_id,
            "result_key": call.result_key,
            "usage": None if call.usage is None else call.usage.model_dump(mode="json"),
            "finished_at": call.finished_at,
            "failure_code": call.failure_code,
            "revision": call.revision,
        }

    def to_model(self, call: InferenceCall) -> InferenceCallOrm:
        return InferenceCallOrm(**self.to_row(call))

    # noinspection PyMethodMayBeStatic
    def from_model(self, model: InferenceCallOrm) -> InferenceCall:
        return InferenceCall(
            id=model.id,
            created_at=model.created_at,
            updated_at=model.updated_at,
            job_id=model.job_id,
            step=model.step,
            attempt=model.attempt,
            provider=model.provider,
            model=model.model,
            actual_model=model.actual_model,
            status=InferenceStatus(model.status),
            provider_request_id=model.provider_request_id,
            result_key=model.result_key,
            usage=None if model.usage is None else Usage.model_validate(model.usage),
            finished_at=model.finished_at,
            failure_code=model.failure_code,
            revision=model.revision,
        )


class SqlAlchemyInferenceCallRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._data_mapper = InferenceCallMapper()

    async def get(self, call_id: UUID) -> InferenceCall | None:
        stmt = select(InferenceCallOrm).where(InferenceCallOrm.id == call_id, InferenceCallOrm.deleted_at.is_(None))
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return None if model is None else self._data_mapper.from_model(model)

    async def find(self, *, job_id: UUID, step: str, attempt: int) -> InferenceCall | None:
        stmt = select(InferenceCallOrm).where(
            InferenceCallOrm.job_id == job_id,
            InferenceCallOrm.step == step,
            InferenceCallOrm.attempt == attempt,
            InferenceCallOrm.deleted_at.is_(None),
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return None if model is None else self._data_mapper.from_model(model)

    async def reserve(self, call: InferenceCall) -> InferenceReservation:
        row = self._data_mapper.to_row(call)

        stmt = (
            insert(InferenceCallOrm)
            .values(**row)
            .on_conflict_do_nothing(constraint="uq_inference_calls_job_step_attempt")
            .returning(InferenceCallOrm.id)
        )
        result = await self._session.execute(stmt)
        inserted = result.scalar_one_or_none()

        if inserted is not None:
            return InferenceReservation(call=call, acquired=True)

        if (existing := await self.find(job_id=call.job_id, step=call.step, attempt=call.attempt)) is None:
            raise RuntimeError(
                f"Inference call conflict for job={call.job_id} step={call.step!r} "
                f"attempt={call.attempt}, but existing row was not found",
            )

        return InferenceReservation(call=existing, acquired=False)

    async def update_versioned(self, call: InferenceCall, *, expected_revision: int) -> bool:
        row = self._data_mapper.to_row(call)

        for field_name in ("id", "created_at", "deleted_at"):
            row.pop(field_name, None)

        stmt = (
            update(InferenceCallOrm)
            .where(
                InferenceCallOrm.id == call.id,
                InferenceCallOrm.revision == expected_revision,
                InferenceCallOrm.deleted_at.is_(None),
            )
            .values(**row)
        )
        result = cast(CursorResult[Any], await self._session.execute(stmt))
        return bool(result.rowcount)

    async def list_by_job(self, job_id: UUID) -> tuple[InferenceCall, ...]:
        stmt = (
            select(InferenceCallOrm)
            .where(InferenceCallOrm.job_id == job_id, InferenceCallOrm.deleted_at.is_(None))
            .order_by(InferenceCallOrm.step.asc(), InferenceCallOrm.attempt.asc())
        )
        result = await self._session.execute(stmt)
        return tuple(self._data_mapper.from_model(model) for model in result.scalars().all())
