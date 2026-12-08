from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token


class WorkerRuntime[TDeps]:
    """Process-scoped composition root через ContextVar."""

    def __init__(self, name: str) -> None:
        self._var: ContextVar[TDeps] = ContextVar(name)

    def get(self) -> TDeps:
        try:
            return self._var.get()
        except LookupError as exc:
            msg = f"{self._var.name} is not initialized in the current context."
            raise RuntimeError(msg) from exc

    def set(self, deps: TDeps) -> Token[TDeps]:
        return self._var.set(deps)

    def reset(self, token: Token[TDeps]) -> None:
        self._var.reset(token)

    @asynccontextmanager
    async def scope(
        self,
        build: Callable[[], Awaitable[TDeps]],
        *,
        close: Callable[[TDeps], Awaitable[None]] | None = None,
    ) -> AsyncIterator[TDeps]:
        deps = await build()
        token = self.set(deps)

        try:
            yield deps
        finally:
            self.reset(token)
            if close is not None:
                await close(deps)
            elif hasattr(deps, "close"):
                await deps.close()  # type: ignore[misc]


__all__ = ["WorkerRuntime"]
