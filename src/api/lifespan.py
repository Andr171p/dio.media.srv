from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from ddf.infra.cache import InMemoryCache
from fastapi import FastAPI

from src.application.auth import Auth


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # noinspection PyUnresolvedReferences
    app.state.auth_cache = InMemoryCache[Auth]()
    yield
