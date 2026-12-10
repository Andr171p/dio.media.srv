from typing import Any, override

from collections.abc import Mapping
from copy import deepcopy
from uuid import UUID

from ddf.application.dtos import OffsetPagination, Page, Sort
from ddf.infra.database.sqlalchemy import DataMapper, SqlAlchemyRepository, update_versioned
from ddf.infra.database.sqlalchemy.utils import paginate
from sqlalchemy import Select, case, select

from src.domain.assets import AssetRef, AssetScope
from src.domain.processing import ProcessingFailure, ProcessingJob, ProcessingStatus
from src.infra.database.models import ProcessingJobOrm

_REUSABLE_STATUSES: tuple[str, ...] = (
    ProcessingStatus.PENDING.value,
    ProcessingStatus.RUNNING.value,
    ProcessingStatus.CANCELLING.value,
    ProcessingStatus.SUCCEEDED.value,
)

_UNFINISHED_STATUSES: tuple[str, ...] = (
    ProcessingStatus.PENDING.value,
    ProcessingStatus.RUNNING.value,
    ProcessingStatus.CANCELLING.value,
)


def _extract_artifact_ids(payload: list[Mapping[str, Any] | None]) -> tuple[UUID, ...]:
    return () if not payload else tuple(UUID(str(raw["id"])) for raw in payload)


def _artifacts_to_json(artifacts: tuple[AssetRef, ...]) -> list[dict[str, Any]]:
    return [{"id": str(artifact.id), "type": artifact.type} for artifact in artifacts]


def _artifacts_from_json(payload: list[Mapping[str, Any]] | None) -> tuple[AssetRef, ...]:
    return () if not payload else tuple(AssetRef(id=UUID(str(raw["id"])), type=str(raw["type"])) for raw in payload)


def _failure_from_model(model: ProcessingJobOrm) -> ProcessingFailure | None:
    return (
        None
        if model.failure_code is None
        else ProcessingFailure(code=model.failure_code, message=model.failure_message)
    )


class ProcessingJobMapper(DataMapper[ProcessingJob, ProcessingJobOrm]):
    def to_model(self, entity: ProcessingJob) -> ProcessingJobOrm:
        failure = entity.failure

        return ProcessingJobOrm(
            id=entity.id,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            deleted_at=entity.deleted_at,
            version=entity.version,
            asset_id=entity.asset_id,
            organization_id=entity.scope.organization_id,
            namespace=entity.scope.namespace,
            operation=entity.operation,
            schema_version=entity.schema_version,
            spec=deepcopy(entity.spec),
            execution=deepcopy(entity.execution),
            fingerprint=entity.fingerprint,
            status=entity.status.value,
            processor_version=entity.processor_version,
            result_version=entity.result_version,
            result=None if entity.result is None else deepcopy(entity.result),
            artifacts=_artifacts_to_json(entity.artifacts),
            failure_code=None if failure is None else failure.code,
            failure_message=None if failure is None else failure.message,
            started_at=entity.started_at,
            finished_at=entity.finished_at,
            cancellation_requested_at=entity.cancellation_requested_at,
        )

    def from_model(self, model: ProcessingJobOrm) -> ProcessingJob:
        return ProcessingJob(
            id=model.id,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            version=model.version,
            asset_id=model.asset_id,
            scope=AssetScope(organization_id=model.organization_id, namespace=model.namespace),
            operation=model.operation,
            schema_version=model.schema_version,
            spec=deepcopy(model.spec),
            execution=deepcopy(model.execution),
            fingerprint=model.fingerprint,
            status=ProcessingStatus(model.status),
            processor_version=model.processor_version,
            result_version=model.result_version,
            result=None if model.result is None else deepcopy(model.result),
            artifacts=_artifacts_from_json(model.artifacts),
            failure=_failure_from_model(model),
            started_at=model.started_at,
            finished_at=model.finished_at,
            cancellation_requested_at=model.cancellation_requested_at,
        )


class SqlAlchemyProcessingJobRepository(SqlAlchemyRepository[ProcessingJob, ProcessingJobOrm]):
    model = ProcessingJobOrm
    data_mapper = ProcessingJobMapper()
    filter_whitelist = (
        "status",
        "operation",
        "organizationId",
        "namespace",
        "assetId",
        "createdAt",
        "startedAt",
        "finishedAt",
        "deletedAt",
    )

    def _active_jobs_stmt(self, asset_id: UUID) -> Select[tuple[ProcessingJobOrm]]:
        return select(self.model).where(self.model.asset_id == asset_id, self.model.deleted_at.is_(None))

    @override
    async def update(self, job: ProcessingJob) -> None:
        await update_versioned(self._session, job, data_mapper=self.data_mapper, model_cls=self.model)

    async def find_reusable(self, *, asset_id: UUID, fingerprint: str) -> ProcessingJob | None:
        unfinished_first = case((self.model.status.in_(_UNFINISHED_STATUSES), 0), else_=1)
        stmt = (
            self._active_jobs_stmt(asset_id)
            .where(self.model.fingerprint == fingerprint, self.model.status.in_(_REUSABLE_STATUSES))
            .order_by(unfinished_first, self.model.created_at.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return None if model is None else self.data_mapper.from_model(model)

    async def find_unfinished_by_asset(self, asset_id: UUID) -> tuple[ProcessingJob, ...]:
        stmt = (
            self._active_jobs_stmt(asset_id)
            .where(self.model.status.in_(_UNFINISHED_STATUSES))
            .order_by(self.model.id.asc())
        )
        result = await self._session.execute(stmt)
        return tuple(self.data_mapper.from_model(model) for model in result.scalars().all())

    async def find_output_ids(self, asset_id: UUID) -> tuple[UUID, ...]:
        stmt = select(self.model.artifacts).where(
            self.model.asset_id == asset_id,
            self.model.status == ProcessingStatus.SUCCEEDED.value,
            self.model.deleted_at.is_(None),
        )
        result = await self._session.execute(stmt)

        unique_ids: dict[UUID, None] = {}

        for artifacts in result.scalars().all():
            for artifact_id in _extract_artifact_ids(artifacts):
                unique_ids.setdefault(artifact_id, None)

        return tuple(unique_ids)

    async def list_by_asset(
        self,
        asset_id: UUID,
        *,
        scope: AssetScope,
        pagination: OffsetPagination,
    ) -> Page[ProcessingJob]:
        stmt = self._active_jobs_stmt(asset_id).where(
            self.model.organization_id == scope.organization_id,
            self.model.namespace == scope.namespace,
        )
        return await paginate(
            session=self._session,
            model=self.model,
            stmt=stmt,
            pagination=pagination,
            from_model=self.data_mapper.from_model,
            sort=Sort(field="created_at", direction="desc"),
        )
