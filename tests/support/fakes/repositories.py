from typing import Any

from copy import deepcopy
from uuid import UUID

from ddf.application.dtos import OffsetPagination, Page
from ddf.application.exceptions import ConcurrentModificationError, UniqueConstraintViolationError

from src.application.inference.repositories import InferenceReservation
from src.domain.assets import Asset, AssetScope
from src.domain.processing import ProcessingJob, ProcessingStatus


def _snapshot[T](entity: T) -> T:
    return deepcopy(entity)


class FakeAssetRepository:
    """In-memory Asset repository returning independent snapshots."""

    def __init__(self, assets: list[Asset] | None = None) -> None:
        self._assets: dict[UUID, Asset] = {asset.id: _snapshot(asset) for asset in assets or []}

    def seed(self, asset: Asset) -> None:
        self._assets[asset.id] = _snapshot(asset)

    async def create(self, asset: Asset) -> None:
        if asset.id in self._assets:
            raise ValueError(f"Asset already exists: {asset.id}")
        self._assets[asset.id] = _snapshot(asset)

    async def update(self, asset: Asset) -> None:
        stored = self._assets.get(asset.id)
        if stored is None:
            raise KeyError(asset.id)
        if getattr(stored, "version", 0) != getattr(asset, "version", 0):
            raise ConcurrentModificationError(asset.id)
        asset.version = stored.version + 1
        self._assets[asset.id] = _snapshot(asset)

    async def read(self, asset_id: UUID) -> Asset | None:
        stored = self._assets.get(asset_id)
        return _snapshot(stored) if stored is not None else None

    async def read_for_update(self, asset_id: UUID, *, skip_locked: bool = False) -> Asset | None:
        del skip_locked
        return await self.read(asset_id)

    async def read_for_share(self, asset_id: UUID) -> Asset | None:
        return await self.read(asset_id)

    async def get_by_ids(self, asset_ids: tuple[UUID, ...] | list[UUID]) -> tuple[Asset, ...]:
        assets: list[Asset] = []
        for asset_id in asset_ids:
            asset = await self.read(asset_id)
            if asset is not None:
                assets.append(asset)
        return tuple(assets)


class FakeProcessingJobRepository:
    """In-memory ProcessingJob repository with reusable lookup semantics."""

    _REUSABLE = frozenset(
        {
            ProcessingStatus.PENDING,
            ProcessingStatus.RUNNING,
            ProcessingStatus.CANCELLING,
            ProcessingStatus.SUCCEEDED,
        }
    )

    def __init__(self, jobs: list[ProcessingJob] | None = None) -> None:
        self._jobs: dict[UUID, ProcessingJob] = {job.id: _snapshot(job) for job in jobs or []}

    def seed(self, job: ProcessingJob) -> None:
        self._jobs[job.id] = _snapshot(job)

    @property
    def jobs(self) -> list[ProcessingJob]:
        return [_snapshot(job) for job in self._jobs.values()]

    async def create(self, job: ProcessingJob) -> ProcessingJob:
        if job.id in self._jobs:
            raise UniqueConstraintViolationError(f"Job already exists: {job.id}")

        unfinished = {
            ProcessingStatus.PENDING,
            ProcessingStatus.RUNNING,
            ProcessingStatus.CANCELLING,
        }
        if any(
            existing.asset_id == job.asset_id
            and existing.fingerprint == job.fingerprint
            and existing.status in unfinished
            and existing.deleted_at is None
            for existing in self._jobs.values()
        ):
            raise UniqueConstraintViolationError(
                "Unique constraint violation error: uq_processing_jobs_asset_fingerprint_active.",
            )

        self._jobs[job.id] = _snapshot(job)
        return job

    async def update(self, job: ProcessingJob) -> None:
        stored = self._jobs.get(job.id)
        if stored is None:
            raise KeyError(job.id)
        if stored.version != job.version:
            raise ConcurrentModificationError(job.id)
        job.version = stored.version + 1
        self._jobs[job.id] = _snapshot(job)

    async def read(self, job_id: UUID) -> ProcessingJob | None:
        stored = self._jobs.get(job_id)
        return _snapshot(stored) if stored is not None else None

    async def read_for_update(self, job_id: UUID, *, skip_locked: bool = False) -> ProcessingJob | None:
        del skip_locked
        return await self.read(job_id)

    async def read_for_share(self, job_id: UUID) -> ProcessingJob | None:
        return await self.read(job_id)

    async def find_reusable(self, *, asset_id: UUID, fingerprint: str) -> ProcessingJob | None:
        unfinished = {
            ProcessingStatus.PENDING,
            ProcessingStatus.RUNNING,
            ProcessingStatus.CANCELLING,
        }
        matches = [
            job
            for job in self._jobs.values()
            if job.asset_id == asset_id
            and job.fingerprint == fingerprint
            and job.status in self._REUSABLE
            and job.deleted_at is None
        ]
        if not matches:
            return None
        matches.sort(
            key=lambda job: (0 if job.status in unfinished else 1, -job.created_at.timestamp()),
        )
        return _snapshot(matches[0])

    async def find_unfinished_by_asset(self, asset_id: UUID) -> tuple[ProcessingJob, ...]:
        unfinished = {
            ProcessingStatus.PENDING,
            ProcessingStatus.RUNNING,
            ProcessingStatus.CANCELLING,
        }
        return tuple(
            _snapshot(job) for job in self._jobs.values() if job.asset_id == asset_id and job.status in unfinished
        )

    async def find_output_ids(self, asset_id: UUID) -> tuple[UUID, ...]:
        ids: list[UUID] = []
        for job in self._jobs.values():
            if job.asset_id != asset_id:
                continue
            ids.extend(artifact.id for artifact in job.artifacts)
        return tuple(ids)

    async def list_by_asset(
        self,
        asset_id: UUID,
        *,
        scope: AssetScope,
        pagination: OffsetPagination,
    ) -> Page[ProcessingJob]:
        items = [_snapshot(job) for job in self._jobs.values() if job.asset_id == asset_id and job.scope == scope]
        items.sort(key=lambda job: job.created_at, reverse=True)
        offset = pagination.offset
        limit = pagination.limit
        page_items = items[offset : offset + limit]
        return Page(items=page_items, total=len(items), offset=offset, limit=limit)


class FakeInferenceCallRepository:
    """In-memory InferenceCall store with reserve semantics."""

    def __init__(self) -> None:
        self._calls: dict[UUID, Any] = {}
        self._by_key: dict[tuple[UUID, str, int], UUID] = {}

    def seed(self, call: Any) -> None:
        self._calls[call.id] = _snapshot(call)
        self._by_key[(call.job_id, call.step, call.attempt)] = call.id

    async def create(self, call: Any) -> None:
        key = (call.job_id, call.step, call.attempt)
        if key in self._by_key:
            raise ValueError("Inference call already exists")
        self._calls[call.id] = _snapshot(call)
        self._by_key[key] = call.id

    async def update(self, call: Any) -> None:
        stored = self._calls.get(call.id)
        if stored is None:
            raise KeyError(call.id)
        if stored.revision != call.revision:
            raise ConcurrentModificationError(call.id)
        self._calls[call.id] = _snapshot(call)

    async def update_versioned(self, call: Any, *, expected_revision: int) -> bool:
        stored = self._calls.get(call.id)
        if stored is None:
            raise KeyError(call.id)
        if stored.revision != expected_revision:
            return False
        self._calls[call.id] = _snapshot(call)
        return True

    async def get(self, call_id: UUID) -> Any | None:
        return await self.read(call_id)

    async def read(self, call_id: UUID) -> Any | None:
        stored = self._calls.get(call_id)
        return _snapshot(stored) if stored is not None else None

    async def find(self, *, job_id: UUID, step: str, attempt: int) -> Any | None:
        existing_id = self._by_key.get((job_id, step, attempt))
        if existing_id is None:
            return None
        return _snapshot(self._calls[existing_id])

    async def reserve(self, call: Any) -> InferenceReservation:
        key = (call.job_id, call.step, call.attempt)
        existing_id = self._by_key.get(key)
        if existing_id is not None:
            return InferenceReservation(call=_snapshot(self._calls[existing_id]), acquired=False)
        self._calls[call.id] = _snapshot(call)
        self._by_key[key] = call.id
        return InferenceReservation(call=_snapshot(call), acquired=True)

    async def list_by_job(self, job_id: UUID) -> tuple[Any, ...]:
        return tuple(_snapshot(call) for call in self._calls.values() if call.job_id == job_id)
