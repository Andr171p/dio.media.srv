from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.application.inference import InferenceCall
from src.infra.database.models import InferenceCallOrm


class SqlAlchemyInferenceCallRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, call_id: UUID) -> ...: ...
