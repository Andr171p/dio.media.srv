from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.domain.processing import ProcessingJob
from src.infra.database.repositories import SqlAlchemyProcessingJobRepository


async def read_processing_job(
    database: async_sessionmaker[AsyncSession],
    job_id: UUID,
) -> ProcessingJob | None:
    async with database() as session:
        return await SqlAlchemyProcessingJobRepository(session).read(job_id)
