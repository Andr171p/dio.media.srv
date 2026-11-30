from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from ddf.application.outbox import OutboxStore
from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.outbox.sqlalchemy import SqlAlchemyOutboxStore
from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.assets import AssetRepository
from src.application.deletion import DeletionConfig
from src.application.security import SecurityPolicyConfig
from src.application.uploads import ExpirationConfig, UploadSessionRepository
from src.infra.clamav import ClamAvClient, ClamAvConfig
from src.infra.database.connection import create_database
from src.infra.database.repositories import SqlAlchemyAssetRepository, SqlAlchemyUploadSessionRepository
from src.infra.outbox import OUTBOX_CHANNEL

security_policy = SecurityPolicyConfig()  # type: ignore[call-arg]

deletion_config = DeletionConfig()

expiration_config = ExpirationConfig()

s3_config = S3Config()  # type: ignore[call-arg]
storage = multipart_storage = s3_client = S3Client(s3_config)

clamav_config = ClamAvConfig()
scanner = clamav_client = ClamAvClient(clamav_config)


@dataclass(frozen=True, slots=True)
class WorkerDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    _exit_stack: AsyncExitStack

    def outbox(self, session: AsyncSession) -> OutboxStore:
        return SqlAlchemyOutboxStore(session, notify_channel=OUTBOX_CHANNEL)

    def asset_repository(self, session: AsyncSession) -> AssetRepository:
        return SqlAlchemyAssetRepository(session)

    def upload_repository(self, session: AsyncSession) -> UploadSessionRepository:
        return SqlAlchemyUploadSessionRepository(session)

    async def close(self) -> None:
        await self._exit_stack.aclose()


_current_deps: ContextVar[WorkerDeps] = ContextVar("worker_deps")


def get_worker_deps() -> WorkerDeps:
    try:
        return _current_deps.get()
    except LookupError as exc:
        msg = "WorkerDeps is not initialized in the current context."
        raise RuntimeError(msg) from exc


@asynccontextmanager
async def session_factory() -> AsyncIterator[AsyncSession]:
    deps = get_worker_deps()
    async with deps.sessionmaker() as session:
        yield session


async def build_worker_deps() -> WorkerDeps:
    exit_stack = AsyncExitStack()

    try:
        pg_config = PostgresConfig()
        engine, sessionmaker = create_database(pg_config)
        exit_stack.push_async_callback(engine.dispose)

        exit_stack.push_async_callback(s3_client.close)
    except Exception:
        await exit_stack.aclose()
        raise
    else:
        return WorkerDeps(sessionmaker=sessionmaker, _exit_stack=exit_stack)


@asynccontextmanager
async def worker_deps_scope() -> AsyncIterator[WorkerDeps]:
    deps = await build_worker_deps()
    token = _current_deps.set(deps)
    try:
        yield deps
    finally:
        _current_deps.reset(token)
        await deps.close()


__all__ = [
    "WorkerDeps",
    "deletion_config",
    "expiration_config",
    "get_worker_deps",
    "multipart_storage",
    "scanner",
    "security_policy",
    "session_factory",
    "storage",
    "worker_deps_scope",
]
