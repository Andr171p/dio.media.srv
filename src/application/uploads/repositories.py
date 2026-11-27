from ddf.application.repositories import Repository

from src.domain.uploads.models import UploadSession

type UploadSessionRepository = Repository[UploadSession]

__all__ = ["UploadSessionRepository"]
