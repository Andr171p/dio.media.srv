from typing import Protocol

from uuid import UUID

from ddf.application.dtos import OffsetPagination, Page
from ddf.application.repositories import LockableRepository, Repository

from src.domain.assets import AssetScope
from src.domain.processing import ProcessingJob


class ProcessingJobRepository(Repository[ProcessingJob], LockableRepository[ProcessingJob], Protocol):
    async def find_reusable(self, *, asset_id: UUID, fingerprint: str) -> ProcessingJob | None:
        """Находит активное или доступное завершённое задание."""

    async def find_unfinished_by_asset(self, asset_id: UUID) -> tuple[ProcessingJob, ...]:
        """Возвращает незавершённые задания исходного ``Asset``."""

    async def find_output_ids(self, asset_id: UUID) -> tuple[UUID, ...]:
        """Возвращает производные ``Assets`` исходного файла."""

    async def list_by_asset(
        self,
        asset_id: UUID,
        *,
        scope: AssetScope,
        pagination: OffsetPagination,
    ) -> Page[ProcessingJob]: ...


__all__ = ["ProcessingJobRepository"]
