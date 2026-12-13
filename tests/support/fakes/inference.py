"""Fake InferenceScope for unit application tests of shared inference flow."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from src.application.inference.events import InferenceUsageUpdated
from src.application.inference.scopes import InferenceScope, InferenceTransaction
from tests.support.fakes.repositories import FakeInferenceCallRepository
from tests.support.fakes.uow import FakeUnitOfWork


def make_inference_scope(
    repository: FakeInferenceCallRepository | None = None,
    *,
    uow: FakeUnitOfWork | None = None,
    published_usage: list[InferenceUsageUpdated] | None = None,
) -> tuple[InferenceScope, FakeInferenceCallRepository, FakeUnitOfWork, list[InferenceUsageUpdated]]:
    """Builds a short-lived scope over in-memory ports."""

    repository = repository or FakeInferenceCallRepository()
    uow = uow or FakeUnitOfWork()
    published_usage = published_usage if published_usage is not None else []

    async def _publish(event: InferenceUsageUpdated) -> None:
        published_usage.append(event)

    @asynccontextmanager
    async def scope() -> AsyncIterator[InferenceTransaction]:
        yield InferenceTransaction(repository=repository, publish_usage=_publish, uow=uow)

    return scope, repository, uow, published_usage


__all__ = ["make_inference_scope"]
