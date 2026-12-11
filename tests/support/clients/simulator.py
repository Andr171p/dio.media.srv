"""Admin client for the HTTP Provider Simulator."""

from __future__ import annotations

import httpx

from tests.support.provider_simulator.scenarios import LatencyProfile, ProviderScenario


class SimulatorAdmin:
    def __init__(self, base_url: str, *, api_key: str = "e2e-test-key") -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key

    async def reset(self) -> None:
        async with httpx.AsyncClient() as client:
            response = await client.post(f"{self._base_url}/__admin/reset", json={"api_key": self._api_key})
            response.raise_for_status()

    async def set_scenario(
        self,
        scenario: ProviderScenario = ProviderScenario.SUCCESS,
        *,
        latency: LatencyProfile = LatencyProfile.INSTANT,
    ) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self._base_url}/__admin/scenario",
                json={
                    "api_key": self._api_key,
                    "scenario": scenario.value,
                    "latency": latency.value,
                },
            )
            response.raise_for_status()
            return response.json()

    async def counters(self) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self._base_url}/__admin/counters",
                params={"api_key": self._api_key},
            )
            response.raise_for_status()
            return response.json()

    async def submission_count(self) -> int:
        return int((await self.counters())["submission_count"])


__all__ = ["SimulatorAdmin"]
