from typing import Protocol

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class HasSessionmaker(Protocol):
    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]: ...


def make_session_factory(get_deps: Callable[[], HasSessionmaker]) -> SessionFactory:
    @asynccontextmanager
    async def session_factory() -> AsyncIterator[AsyncSession]:
        deps = get_deps()
        async with deps.sessionmaker() as session:
            yield session

    return session_factory


__all__ = ["HasSessionmaker", "SessionFactory", "make_session_factory"]
