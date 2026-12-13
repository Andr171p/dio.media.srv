"""Симулятор Yandex OCR ``/ocr/v1/recognizeText`` для CI без платных запросов."""

from __future__ import annotations

from typing import Annotated, Any

import asyncio

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .scenarios import LATENCY_SECONDS, ProviderScenario
from .state import STATE

router = APIRouter()


def _api_key(authorization: str | None) -> str:
    if not authorization:
        return "anonymous"
    return authorization.split(" ", 1)[-1].strip() or "anonymous"


def _success_payload(*, width: int = 100, height: int = 50, text: str = "DIOS 12345") -> dict[str, Any]:
    return {
        "result": {
            "textAnnotation": {
                "width": width,
                "height": height,
                "fullText": text,
                "rotate": "ANGLE_0",
                "blocks": [
                    {
                        "lines": [
                            {
                                "text": text,
                                "boundingBox": {
                                    "vertices": [
                                        {"x": 0, "y": 0},
                                        {"x": width, "y": 0},
                                        {"x": width, "y": height},
                                        {"x": 0, "y": height},
                                    ]
                                },
                            }
                        ]
                    }
                ],
            }
        },
        "ignoredExtraField": True,
    }


@router.post("/ocr/v1/recognizeText")
async def recognize_text(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    api_key = _api_key(authorization)
    state = STATE.begin_request(api_key)

    try:
        if state.scenario is ProviderScenario.RATE_LIMITED:
            raise HTTPException(status_code=429, detail="rate limited")

        if state.scenario is ProviderScenario.UNAVAILABLE:
            raise HTTPException(status_code=503, detail="unavailable")

        if authorization and "forbidden" in authorization.lower():
            raise HTTPException(status_code=403, detail="forbidden")

        if api_key in {"", "anonymous"} or api_key == "bad-key":
            raise HTTPException(status_code=401, detail="unauthorized")

        await asyncio.sleep(LATENCY_SECONDS[state.latency])

        body: dict[str, Any] = await request.json()
        model = str(body.get("model") or "")
        STATE.mark_collect(api_key)  # reuse collect counter as OCR request marker

        if state.scenario is ProviderScenario.INVALID_RESPONSE:
            return Response(content="{not-json", media_type="application/json", status_code=200)

        if state.scenario is ProviderScenario.SUCCESS and body.get("languageCodes") == ["__empty__"]:
            return JSONResponse(
                content=_success_payload(text=""),
                headers={"x-request-id": f"sim-{model or 'none'}"},
            )

        payload = _success_payload()
        # Строковые координаты — адаптер должен нормализовать через pydantic/int coercion или отклонить.
        if body.get("mimeType") == "image/jpeg":
            payload["result"]["textAnnotation"]["blocks"][0]["lines"][0]["boundingBox"]["vertices"] = [
                {"x": "0", "y": "0"},
                {"x": "100", "y": "0"},
                {"x": "100", "y": "50"},
                {"x": "0", "y": "50"},
            ]

        return JSONResponse(
            content=payload,
            headers={"x-request-id": f"sim-{model or 'none'}"},
        )
    finally:
        STATE.end_request(api_key)


__all__ = ["router"]
