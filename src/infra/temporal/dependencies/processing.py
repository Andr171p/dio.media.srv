from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from ddf.application.outbox import OutboxStore
from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.assets import AssetRepository
from src.application.processing import ProcessingConfig, ProcessingJobRepository
from src.application.processing.progress import ThrottledProgressReporter
from src.application.processing.publication import PublicationTransaction
from src.application.video_analysis.config import VideoAnalysisConfig
from src.infra.brokers import rabbit_publisher_scope
from src.infra.database.connection import create_database
from src.infra.database.repositories import SqlAlchemyAssetRepository, SqlAlchemyProcessingJobRepository
from src.infra.outbox import OUTBOX_CHANNEL
from src.infra.temporal.config import TranscriptionWorkerConfig

from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class ProcessingDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    config: ProcessingConfig
    video_config: VideoAnalysisConfig
    storage: S3Client
    recognition_concurrency: int
    progress: ThrottledProgressReporter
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
session_factory = make_session_factory(get_processing_deps)


@asynccontextmanager
async def publication_scope() -> AsyncIterator[PublicationTransaction]:
    deps = get_processing_deps()

    async with session_factory() as session:
        yield PublicationTransaction(
            asset_repository=deps.asset_repository(session),
            job_repository=deps.job_repository(session),
            outbox=deps.outbox(session),
            uow=session,
        )


async def build_processing_deps() -> ProcessingDeps:
    exit_stack = AsyncExitStack()

    try:
        pg_config = PostgresConfig()
        engine, sessionmaker = create_database(pg_config)
        exit_stack.push_async_callback(engine.dispose)

        storage = S3Client(S3Config())
        exit_stack.push_async_callback(storage.close)

        publisher = await exit_stack.enter_async_context(rabbit_publisher_scope(persist=False))

        processing_config = ProcessingConfig()
        video_config = VideoAnalysisConfig()
        transcription_worker_config = TranscriptionWorkerConfig()

        return ProcessingDeps(
            sessionmaker=sessionmaker,
            config=processing_config,
            video_config=video_config,
            storage=storage,
            recognition_concurrency=transcription_worker_config.recognition_concurrency,
            progress=ThrottledProgressReporter(publisher),
            _exit_stack=exit_stack,
        )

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
    "publication_scope",
    "session_factory",
]
