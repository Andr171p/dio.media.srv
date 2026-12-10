from __future__ import annotations

from typing import Annotated, Any

import asyncio
import time

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .audio import duration_ms_from_base64_wav
from .scenarios import LATENCY_SECONDS, OPERATION_READY_SECONDS, ProviderScenario
from .state import STATE

router = APIRouter()


def _api_key(authorization: str | None) -> str:
    if not authorization:
        return "anonymous"
    # "Api-Key xxx" or "Bearer xxx"
    return authorization.split(" ", 1)[-1].strip() or "anonymous"


@router.post("/stt/v3/recognizeFileAsync")
async def recognize_file_async(request: Request, authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
    api_key = _api_key(authorization)
    state = STATE.begin_request(api_key)
    try:
        if state.scenario is ProviderScenario.RATE_LIMITED:
            raise HTTPException(status_code=429, detail="rate limited")
        if state.scenario is ProviderScenario.UNAVAILABLE:
            raise HTTPException(status_code=503, detail="unavailable")

        await asyncio.sleep(LATENCY_SECONDS[state.latency])

        body: dict[str, Any] = await request.json()
        content_b64 = str(body.get("content") or "")
        duration_ms = duration_ms_from_base64_wav(content_b64)
        lang_codes = (
            body.get("recognitionModel", {})
            .get("languageRestriction", {})
            .get("languageCode", ["ru-RU"])
        )
        language = lang_codes[0] if lang_codes else "ru-RU"

        failed = state.scenario is ProviderScenario.OPERATION_FAILED
        op = STATE.create_operation(
            api_key,
            duration_ms=duration_ms,
            ready_delay_s=OPERATION_READY_SECONDS[state.latency],
            failed=failed,
            language=language,
        )

        if state.scenario is ProviderScenario.INVALID_RESPONSE:
            return JSONResponse(content={"not_an_operation": True})

        return JSONResponse(content={"id": op.id, "done": False})
    finally:
        STATE.end_request(api_key)


@router.get("/operations/{operation_id}")
async def get_operation(operation_id: str, authorization: Annotated[str | None, Header()] = None) -> JSONResponse:
    api_key = _api_key(authorization)
    op = STATE.get_operation(api_key, operation_id)
    if op is None:
        raise HTTPException(status_code=404, detail="operation not found")

    state = STATE.configure(api_key)
    if operation_id in state.lost_response_ids and state.scenario is ProviderScenario.RESPONSE_LOST:
        # Never becomes done — poll keeps returning pending until workflow times out / cancels.
        return JSONResponse(content={"id": operation_id, "done": False})

    done = time.monotonic() >= op.ready_at
    payload: dict[str, Any] = {"id": operation_id, "done": done}
    if done and op.failed:
        payload["error"] = {"code": 13, "message": "simulated operation failure"}
    return JSONResponse(content=payload)


@router.get("/stt/v3/getRecognition")
async def get_recognition(
    operation_id: Annotated[str, Query()],
    authorization: Annotated[str | None, Header()] = None,
) -> PlainTextResponse:
    api_key = _api_key(authorization)
    STATE.mark_collect(api_key)
    op = STATE.get_operation(api_key, operation_id)
    if op is None:
        raise HTTPException(status_code=404, detail="operation not found")

    state = STATE.configure(api_key)
    if state.scenario is ProviderScenario.INVALID_RESPONSE:
        return PlainTextResponse("not-json\n", media_type="application/x-ndjson")

    duration_s = op.duration_ms / 1000.0
    end_ms = op.duration_ms
    event = {
        "result": {
            "final": {
                "alternatives": [
                    {
                        "text": "привет мир",
                        "startTimeMs": "0",
                        "endTimeMs": str(end_ms),
                        "words": [
                            {"text": "привет", "startTimeMs": "0", "endTimeMs": str(end_ms // 2)},
                            {"text": "мир", "startTimeMs": str(end_ms // 2), "endTimeMs": str(end_ms)},
                        ],
                        "languages": [{"languageCode": op.language, "probability": 1.0}],
                    }
                ],
                "channelTag": "0",
            },
            "audioCursors": {"receivedDataMs": str(end_ms), "finalIndex": "0"},
        }
    }
    # NDJSON line
    import json

    _ = duration_s
    return PlainTextResponse(json.dumps(event) + "\n", media_type="application/x-ndjson")


__all__ = ["router"]
