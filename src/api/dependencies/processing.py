from typing import Annotated

from fastapi import Depends

from src.application.processing import ProcessingConfig, ProcessingJobRepository
from src.infra.database.repositories import SqlAlchemyProcessingJobRepository

from .db import DBSession

processing_config = ProcessingConfig()


async def get_job_repository(session: DBSession) -> ProcessingJobRepository:
    return SqlAlchemyProcessingJobRepository(session)


ProcessingJobRepositoryDep = Annotated[ProcessingJobRepository, Depends(get_job_repository)]

__all__ = ["ProcessingJobRepositoryDep", "processing_config"]
