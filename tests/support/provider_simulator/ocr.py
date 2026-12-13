"""Симулятор Yandex OCR ``/ocr/v1/recognizeText`` для CI без платных запросов."""

from __future__ import annotations

import base64
import struct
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


def _image_size(content_b64: object) -> tuple[int, int]:
    """Читает width/height из PNG/JPEG, чтобы annotation совпадал с PreparedImage."""

    if not isinstance(content_b64, str) or not content_b64:
        return 100, 50

    try:
        raw = base64.b64decode(content_b64, validate=False)
    except Exception:
        return 100, 50

    if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 24:
        width, height = struct.unpack(">II", raw[16:24])
        if width > 0 and height > 0:
            return int(width), int(height)

    if raw.startswith(b"\xff\xd8\xff"):
        # Minimal SOF0/SOF2 scan for JPEG dimensions.
        i = 2
        while i + 9 < len(raw):
            if raw[i] != 0xFF:
                break
            marker = raw[i + 1]
            if marker in {0xC0, 0xC1, 0xC2}:
                height, width = struct.unpack(">HH", raw[i + 5 : i + 9])
                if width > 0 and height > 0:
                    return int(width), int(height)
                break
            if marker in {0xD8, 0xD9}:
                i += 2
                continue
            if i + 3 >= len(raw):
                break
            length = struct.unpack(">H", raw[i + 2 : i + 4])[0]
            i += 2 + length

    return 100, 50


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

        width, height = _image_size(body.get("content"))
        payload = _success_payload(width=width, height=height)
        # Строковые координаты — адаптер должен нормализовать через pydantic/int coercion или отклонить.
        if body.get("mimeType") in {"image/jpeg", "JPEG"}:
            payload["result"]["textAnnotation"]["blocks"][0]["lines"][0]["boundingBox"]["vertices"] = [
                {"x": "0", "y": "0"},
                {"x": str(width), "y": "0"},
                {"x": str(width), "y": str(height)},
                {"x": "0", "y": str(height)},
            ]

        return JSONResponse(
            content=payload,
            headers={"x-request-id": f"sim-{model or 'none'}"},
        )
    finally:
        STATE.end_request(api_key)


__all__ = ["router"]
