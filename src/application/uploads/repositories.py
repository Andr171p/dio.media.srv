from typing import Protocol

from datetime import datetime
from uuid import UUID

from ddf.application.repositories import Repository

from src.domain.uploads.models import UploadSession


class UploadSessionRepository(Repository[UploadSession], Protocol):
    async def read_by_asset_id(self, asset_id: UUID) -> UploadSession | None: ...

    async def find_expired(self, *, now: datetime, limit: int) -> tuple[UploadSession, ...]: ...


__all__ = ["UploadSessionRepository"]
