from collections.abc import AsyncIterator, Callable

import pytest
from ddf.infra.cache import InMemoryCache
from ddf.infra.s3 import S3Client
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.api.app import app as application
from src.api.dependencies import db as db_deps
from src.api.dependencies import storage as storage_deps
from src.api.dependencies import uploads as uploads_deps
from src.api.dependencies.auth import get_current_auth
from src.api.routers.user.v1 import assets as assets_router
from src.api.routers.user.v1 import uploads as uploads_router
from src.application.auth import Auth, AuthUser
from src.application.uploads.config import MiB, UploadConfig

API_PREFIX = "/api/user/v1"


@pytest.fixture
def upload_config() -> UploadConfig:
    """Компактные пороги: single для маленьких файлов, multipart при >= 5 MiB."""
    return UploadConfig(
        max_size_bytes=100 * MiB,
        multipart_threshold_bytes=5 * MiB,
        multipart_part_size_bytes=5 * MiB,
    )


@pytest.fixture
async def app(
    monkeypatch: pytest.MonkeyPatch,
    database: async_sessionmaker[AsyncSession],
    db_engine: AsyncEngine,
    s3_client: S3Client,
    upload_config: UploadConfig,
    user_auth: AuthUser,
):
    monkeypatch.setattr(db_deps, "engine", db_engine)
    monkeypatch.setattr(db_deps, "sessionmaker", database)
    monkeypatch.setattr(storage_deps, "s3_client", s3_client)
    monkeypatch.setattr(uploads_deps, "upload_config", upload_config)
    monkeypatch.setattr(uploads_router, "s3_client", s3_client)
    monkeypatch.setattr(uploads_router, "upload_config", upload_config)
    monkeypatch.setattr(assets_router, "s3_client", s3_client)

    application.state.auth_cache = InMemoryCache[Auth]()

    def bind_auth(auth: Auth) -> None:
        application.dependency_overrides[get_current_auth] = lambda: auth

    bind_auth(user_auth)
    application.state.bind_auth = bind_auth

    yield application

    application.dependency_overrides.clear()


@pytest.fixture
async def api_client(app) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def bind_auth(app) -> Callable[[Auth], None]:
    return app.state.bind_auth
