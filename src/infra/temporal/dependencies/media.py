from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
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
from src.infra.temporal.dependencies.runtime import WorkerRuntime
from src.infra.temporal.dependencies.session import make_session_factory

# --- process-lifetime (module-level) ---

security_policy = SecurityPolicyConfig()  # type: ignore[call-arg]
deletion_config = DeletionConfig()
expiration_config = ExpirationConfig()

s3_config = S3Config()
storage = multipart_storage = s3_client = S3Client(s3_config)

clamav_config = ClamAvConfig()
scanner = clamav_client = ClamAvClient(clamav_config)


# --- scoped via AsyncSession ---


@dataclass(frozen=True, slots=True)
class MediaDeps:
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


# --- runtime wiring ---

runtime = WorkerRuntime[MediaDeps]("media_worker_deps")
get_media_deps = runtime.get
# Protocol attr vs field/@property — same runtime shape.
session_factory = make_session_factory(get_media_deps)  # type: ignore[arg-type]


async def build_media_deps() -> MediaDeps:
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
        return MediaDeps(sessionmaker=sessionmaker, _exit_stack=exit_stack)


@asynccontextmanager
async def media_deps_scope() -> AsyncIterator[MediaDeps]:
    async with runtime.scope(build_media_deps) as deps:
        yield deps


__all__ = [
    "MediaDeps",
    "deletion_config",
    "expiration_config",
    "get_media_deps",
    "media_deps_scope",
    "multipart_storage",
    "scanner",
    "security_policy",
    "session_factory",
    "storage",
]
