from typing import Protocol

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class HasSessionmaker(Protocol):
    sessionmaker: async_sessionmaker[AsyncSession]


def make_session_factory[TDeps: HasSessionmaker](
    get_deps: Callable[[], TDeps],
) -> Callable[[], AbstractAsyncContextManager[AsyncSession]]:
    @asynccontextmanager
    async def session_factory() -> AsyncIterator[AsyncSession]:
        deps = get_deps()
        async with deps.sessionmaker() as session:
            yield session

    return session_factory


__all__ = ["HasSessionmaker", "make_session_factory"]
