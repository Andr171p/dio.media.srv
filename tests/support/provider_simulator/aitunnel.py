from __future__ import annotations

from typing import Annotated, Any

import asyncio

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from .audio import duration_ms_from_wav_bytes
from .scenarios import LATENCY_SECONDS, ProviderScenario
from .state import STATE

router = APIRouter()


def _auth_key(authorization: str | None) -> str:
    if not authorization:
        return "anonymous"
    parts = authorization.split(" ", 1)
    return parts[-1].strip() or "anonymous"


def _transcript_payload(*, duration_ms: int, response_format: str, language: str | None) -> dict[str, Any]:
    duration_s = duration_ms / 1000.0
    text = "привет мир"
    lang = language or "ru"
    base: dict[str, Any] = {
        "text": text,
        "language": lang,
        "duration": duration_s,
        "usage": {"seconds": duration_s, "total_tokens": 10, "cost_rub": 0.01},
    }
    if response_format in {"verbose_json", "diarized_json"}:
        base["segments"] = [
            {
                "text": text,
                "start": 0.0,
                "end": duration_s,
                "words": [
                    {"word": "привет", "start": 0.0, "end": duration_s / 2},
                    {"word": "мир", "start": duration_s / 2, "end": duration_s},
                ],
            }
        ]
        base["words"] = base["segments"][0]["words"]
    return base


@router.post("/v1/audio/transcriptions")
async def create_transcription(
    file: Annotated[UploadFile, File()],
    model: Annotated[str, Form()],
    language: Annotated[str | None, Form()] = None,
    response_format: Annotated[str, Form()] = "json",
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    api_key = _auth_key(authorization)
    state = STATE.begin_request(api_key)
    try:
        if state.scenario is ProviderScenario.RATE_LIMITED:
            raise HTTPException(status_code=429, detail="rate limited")
        if state.scenario is ProviderScenario.UNAVAILABLE:
            raise HTTPException(status_code=503, detail="unavailable")

        await asyncio.sleep(LATENCY_SECONDS[state.latency])

        if state.scenario is ProviderScenario.RESPONSE_LOST:
            # Connection-style failure after counting the paid attempt.
            raise HTTPException(status_code=500, detail="response lost")

        if state.scenario is ProviderScenario.INVALID_RESPONSE:
            return JSONResponse(content=["not", "an", "object"])

        if state.scenario is ProviderScenario.SLOW:
            await asyncio.sleep(0.4)

        payload = await file.read()
        duration_ms = duration_ms_from_wav_bytes(payload)
        body = _transcript_payload(duration_ms=duration_ms, response_format=response_format, language=language)
        body["model"] = model
        return JSONResponse(content=body, headers={"x-request-id": f"sim-{state.submission_count}"})
    finally:
        STATE.end_request(api_key)


__all__ = ["router"]
