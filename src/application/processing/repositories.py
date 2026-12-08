from typing import Protocol

from uuid import UUID

from ddf.application.repositories import LockableRepository, Repository

from src.domain.processing import ProcessingJob

type LockableProcessingJobRepository = LockableRepository[ProcessingJob]


class ProcessingJobRepository(Repository[ProcessingJob], Protocol):
    async def find_reusable(self, *, asset_id: UUID, fingerprint: str) -> ProcessingJob | None:
        """Находит активное или доступное завершённое задание."""

    async def find_unfinished_by_asset(self, asset_id: UUID) -> tuple[ProcessingJob, ...]:
        """Возвращает незавершённые задания исходного ``Asset``."""

    async def find_output_ids(self, asset_id: UUID) -> tuple[UUID, ...]:
        """Возвращает производные ``Assets`` исходного файла."""


__all__ = ["LockableProcessingJobRepository", "ProcessingJobRepository"]
