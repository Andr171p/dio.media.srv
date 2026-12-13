"""HTTP Provider Simulator for AI Tunnel + SpeechKit (test-only)."""

from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel, Field

from . import aitunnel, ocr, speechkit
from .scenarios import LatencyProfile, ProviderScenario
from .state import STATE

app = FastAPI(title="Media Provider Simulator", version="1.0.0")
app.include_router(aitunnel.router)
app.include_router(speechkit.router)
app.include_router(ocr.router)


class ScenarioRequest(BaseModel):
    api_key: str = Field(default="e2e-test-key")
    scenario: ProviderScenario = ProviderScenario.SUCCESS
    latency: LatencyProfile = LatencyProfile.INSTANT


class ResetRequest(BaseModel):
    api_key: str | None = "e2e-test-key"


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/__admin/reset")
async def admin_reset(body: ResetRequest) -> dict[str, str]:
    STATE.reset(body.api_key)
    return {"status": "reset"}


@app.post("/__admin/scenario")
async def admin_scenario(body: ScenarioRequest) -> dict[str, object]:
    STATE.configure(body.api_key, scenario=body.scenario, latency=body.latency)
    return STATE.snapshot(body.api_key)


@app.get("/__admin/counters")
async def admin_counters(api_key: str = "e2e-test-key") -> dict[str, object]:
    return STATE.snapshot(api_key)


__all__ = ["app"]
