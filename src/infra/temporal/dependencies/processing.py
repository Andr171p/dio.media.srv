from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from ddf.application.outbox import OutboxStore
from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.assets import AssetRepository
from src.application.processing import ProcessingConfig, ProcessingJobRepository
from src.infra.database.connection import create_database
from src.infra.database.repositories import SqlAlchemyAssetRepository, SqlAlchemyProcessingJobRepository
from src.infra.outbox import OUTBOX_CHANNEL

from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class ProcessingDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    config: ProcessingConfig
    _exit_stack: AsyncExitStack

    def outbox(self, session: AsyncSession) -> OutboxStore:
        return SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)

    def asset_repository(self, session: AsyncSession) -> AssetRepository:
        return SqlAlchemyAssetRepository(session)

    def job_repository(self, session: AsyncSession) -> ProcessingJobRepository:
        return SqlAlchemyProcessingJobRepository(session)

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[ProcessingDeps]("processing_worker_deps")

get_processing_deps: Callable[[], ProcessingDeps] = runtime.get
session_factory = make_session_factory(get_processing_deps)  # type: ignore[arg-type]


async def build_processing_deps() -> ProcessingDeps:
    exit_stack = AsyncExitStack()

    try:
        pg_config = PostgresConfig()
        engine, sessionmaker = create_database(pg_config)

        processing_config = ProcessingConfig()

        exit_stack.push_async_callback(engine.dispose)

        return ProcessingDeps(sessionmaker=sessionmaker, config=processing_config, _exit_stack=exit_stack)

    except BaseException:
        await exit_stack.aclose()
        raise


@asynccontextmanager
async def processing_deps_scope() -> AsyncIterator[ProcessingDeps]:
    async with runtime.scope(build_processing_deps) as deps:
        yield deps


__all__ = [
    "ProcessingDeps",
    "build_processing_deps",
    "get_processing_deps",
    "processing_deps_scope",
    "session_factory",
]
