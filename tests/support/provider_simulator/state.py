from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from uuid import uuid4

from .scenarios import LatencyProfile, ProviderScenario


@dataclass
class OperationState:
    id: str
    created_at: float
    ready_at: float
    duration_ms: int
    failed: bool = False
    language: str = "ru-RU"


@dataclass
class KeyState:
    scenario: ProviderScenario = ProviderScenario.SUCCESS
    latency: LatencyProfile = LatencyProfile.INSTANT
    submission_count: int = 0
    active_requests: int = 0
    poll_count: int = 0
    collect_count: int = 0
    operations: dict[str, OperationState] = field(default_factory=dict)
    # When RESPONSE_LOST: accept submit but never complete / return empty once.
    lost_response_ids: set[str] = field(default_factory=set)
    last_vision_request: dict[str, object] | None = None
    vision_release: asyncio.Event = field(default_factory=asyncio.Event)


class SimulatorState:
    """Thread-safe state keyed by API key for test isolation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_key: dict[str, KeyState] = {}

    def _key_state(self, api_key: str) -> KeyState:
        if api_key not in self._by_key:
            self._by_key[api_key] = KeyState()
        return self._by_key[api_key]

    def reset(self, api_key: str | None = None) -> None:
        with self._lock:
            if api_key is None:
                self._by_key.clear()
            else:
                self._by_key[api_key] = KeyState()

    def configure(
        self,
        api_key: str,
        *,
        scenario: ProviderScenario | None = None,
        latency: LatencyProfile | None = None,
    ) -> KeyState:
        with self._lock:
            state = self._key_state(api_key)
            if scenario is not None:
                state.scenario = scenario
                if scenario is ProviderScenario.PAUSED:
                    state.vision_release.clear()
                else:
                    state.vision_release.set()
            if latency is not None:
                state.latency = latency
            return state

    def snapshot(self, api_key: str) -> dict[str, object]:
        with self._lock:
            state = self._key_state(api_key)
            return {
                "scenario": state.scenario.value,
                "latency": state.latency.value,
                "submission_count": state.submission_count,
                "active_requests": state.active_requests,
                "poll_count": state.poll_count,
                "collect_count": state.collect_count,
                "operations": len(state.operations),
                "last_vision_request": state.last_vision_request,
            }

    def begin_request(self, api_key: str) -> KeyState:
        with self._lock:
            state = self._key_state(api_key)
            state.active_requests += 1
            state.submission_count += 1
            return state

    def end_request(self, api_key: str) -> None:
        with self._lock:
            state = self._key_state(api_key)
            state.active_requests = max(0, state.active_requests - 1)

    def create_operation(
        self,
        api_key: str,
        *,
        duration_ms: int,
        ready_delay_s: float,
        failed: bool,
        language: str,
    ) -> OperationState:
        with self._lock:
            state = self._key_state(api_key)
            op = OperationState(
                id=str(uuid4()),
                created_at=time.monotonic(),
                ready_at=time.monotonic() + ready_delay_s,
                duration_ms=duration_ms,
                failed=failed,
                language=language,
            )
            state.operations[op.id] = op
            if state.scenario is ProviderScenario.RESPONSE_LOST:
                state.lost_response_ids.add(op.id)
            return op

    def get_operation(self, api_key: str, operation_id: str) -> OperationState | None:
        with self._lock:
            state = self._key_state(api_key)
            state.poll_count += 1
            return state.operations.get(operation_id)

    def mark_collect(self, api_key: str) -> None:
        with self._lock:
            self._key_state(api_key).collect_count += 1

    def record_vision_request(self, api_key: str, request: dict[str, object]) -> None:
        with self._lock:
            self._key_state(api_key).last_vision_request = request


STATE = SimulatorState()

__all__ = ["STATE", "KeyState", "OperationState", "SimulatorState"]
