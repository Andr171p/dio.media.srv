import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from src.application.inference import InferenceCallRepository, InferenceUsageUpdated
from src.application.inference.scopes import InferenceScope, InferenceTransaction, UsagePublisher
from src.infra.database.repositories import SqlAlchemyInferenceCallRepository

from .session import SessionFactory

logger = logging.getLogger(__name__)


async def log_inference_usage(event: InferenceUsageUpdated) -> None:
    logger.info(
        "Inference usage update requested",
        extra={"inference_call_id": str(event.call_id), "inference_revision": event.revision},
    )


def inference_repository(session: AsyncSession) -> InferenceCallRepository:
    return SqlAlchemyInferenceCallRepository(session)


def make_inference_scope(session_factory: SessionFactory, *, publish_usage: UsagePublisher) -> InferenceScope:
    @asynccontextmanager
    async def scope() -> AsyncIterator[InferenceTransaction]:
        async with session_factory() as session:
            yield InferenceTransaction(
                repository=inference_repository(session),
                publish_usage=publish_usage,
                uow=session,
            )

    return scope


__all__ = ["inference_repository", "log_inference_usage", "make_inference_scope"]
