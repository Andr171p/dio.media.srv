from typing import Annotated

from fastapi import Depends

from src.api.dependencies.db import DBSession
from src.application.uploads import UploadConfig, UploadSessionRepository
from src.infra.database.repositories import SqlAlchemyUploadSessionRepository

upload_config = UploadConfig()


def get_upload_session_repository(session: DBSession) -> UploadSessionRepository:
    return SqlAlchemyUploadSessionRepository(session)


UploadSessionRepositoryDep = Annotated[UploadSessionRepository, Depends(get_upload_session_repository)]

__all__ = ["UploadSessionRepositoryDep", "upload_config"]
