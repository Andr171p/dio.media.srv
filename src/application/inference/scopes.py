"""Фабрика коротких транзакций."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

from ddf.application.uow import UnitOfWork

from .events import InferenceUsageUpdated
from .repositories import InferenceCallRepository

type UsagePublisher = Callable[[InferenceUsageUpdated], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class InferenceTransaction:
    repository: InferenceCallRepository
    publish_usage: UsagePublisher
    uow: UnitOfWork


type InferenceScope = Callable[[], AbstractAsyncContextManager[InferenceTransaction]]

__all__ = ["InferenceScope", "InferenceTransaction", "UsagePublisher"]
