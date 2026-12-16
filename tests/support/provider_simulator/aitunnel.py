from __future__ import annotations

from typing import Annotated, Any

import asyncio
import hashlib
import json
from http import HTTPStatus

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from .audio import duration_ms_from_wav_bytes
from .ocr import _image_size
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


VISION_RESULT = {
    "kind": "screenshot",
    "description": "На изображении открыто окно приложения.",
    "observations": ["Видна панель приложения."],
    "limitations": [],
}
VISION_USAGE = {"prompt_tokens": 44, "completion_tokens": 16, "total_tokens": 60, "cost_rub": "0.012345"}


@router.post("/v1/chat/completions")
async def create_vision_completion(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    api_key = _auth_key(authorization)
    state = STATE.begin_request(api_key)
    scenario = state.scenario
    request_id = f"sim-vision-{state.submission_count}"
    headers = {"x-request-id": request_id}
    try:
        if scenario is ProviderScenario.RATE_LIMITED:
            raise HTTPException(HTTPStatus.TOO_MANY_REQUESTS, "rate limited", headers=headers)
        if scenario in {ProviderScenario.UNAVAILABLE, ProviderScenario.RESPONSE_LOST}:
            raise HTTPException(HTTPStatus.SERVICE_UNAVAILABLE, "unavailable", headers=headers)

        body = await request.json()
        system, user = body["messages"]
        image = next(item for item in user["content"] if item["type"] == "image_url")
        prompt = next(item["text"] for item in user["content"] if item["type"] == "text")
        data_url = image["image_url"]["url"]
        if not data_url.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
            raise HTTPException(HTTPStatus.BAD_REQUEST, "expected inline image", headers=headers)
        width, height = _image_size(data_url.split(",", 1)[1])
        STATE.record_vision_request(
            api_key,
            {
                "model": body["model"],
                "max_tokens": body["max_tokens"],
                "width": width,
                "height": height,
                "system_prompt_sha256": hashlib.sha256(system["content"].encode()).hexdigest(),
                "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            },
        )

        if scenario is ProviderScenario.PAUSED:
            async with asyncio.timeout(30):
                await state.vision_release.wait()
        else:
            await asyncio.sleep(LATENCY_SECONDS[state.latency])

        result = VISION_RESULT if scenario is not ProviderScenario.INVALID_RESPONSE else {"kind": "screenshot"}
        return JSONResponse(
            {
                "id": request_id,
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "length" if scenario is ProviderScenario.TRUNCATED_RESPONSE else "stop",
                        "message": {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)},
                    }
                ],
                "usage": VISION_USAGE,
            },
            headers=headers,
        )
    finally:
        STATE.end_request(api_key)


__all__ = ["VISION_RESULT", "VISION_USAGE", "router"]
