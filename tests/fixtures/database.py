from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from ddf.infra.database.sqlalchemy import PostgresConfig
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from src.infra.database.connection import create_database

ROOT = Path(__file__).resolve().parents[2]
POSTGRES_IMAGE = "postgres:18.6-alpine"
TRUNCATE_TABLES = (
    "outbox_messages",
    "inference_calls",
    "processing_jobs",
    "upload_sessions",
    "assets",
)


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer(POSTGRES_IMAGE) as container:
        yield container


@pytest.fixture(scope="session")
def postgres_config(postgres_container: PostgresContainer) -> PostgresConfig:
    return PostgresConfig(
        host=postgres_container.get_container_host_ip(),
        port=int(postgres_container.get_exposed_port(5432)),
        username=postgres_container.username,
        password=postgres_container.password,
        db=postgres_container.dbname,
    )


@pytest.fixture(scope="session")
def alembic_upgrade(postgres_config: PostgresConfig) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", postgres_config.uri.replace("+asyncpg", ""))
    # migrations/env.py reads PostgresConfig from env — set process env for alembic.
    import os

    os.environ["POSTGRES_HOST"] = postgres_config.host
    os.environ["POSTGRES_PORT"] = str(postgres_config.port)
    os.environ["POSTGRES_USERNAME"] = postgres_config.username
    os.environ["POSTGRES_PASSWORD"] = postgres_config.password
    os.environ["POSTGRES_DB"] = postgres_config.db
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
def db_engine(postgres_config: PostgresConfig, alembic_upgrade: None) -> Iterator[AsyncEngine]:
    engine, _ = create_database(postgres_config)
    yield engine
    # dispose happens in async fixture below / sync dispose
    engine.sync_engine.dispose()


@pytest.fixture(scope="session")
def db_sessionmaker(db_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
async def database(
    db_sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    async with db_sessionmaker() as session:
        for table in TRUNCATE_TABLES:
            await session.execute(text(f"TRUNCATE TABLE {table} RESTART IDENTITY CASCADE"))
        await session.commit()
    yield db_sessionmaker
