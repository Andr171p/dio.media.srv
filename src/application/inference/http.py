from typing import Any, NamedTuple

import json
from decimal import Decimal
from http import HTTPMethod, HTTPStatus

import aiohttp

from .provider_errors import ProviderError, ProviderErrorType

_REJECTED_STATUS_CODES: frozenset[int] = frozenset(
    {
        HTTPStatus.BAD_REQUEST,
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.PAYMENT_REQUIRED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    }
)


class HttpResponse(NamedTuple):
    body: bytes
    request_id: str | None = None


async def request(
    session: aiohttp.ClientSession,
    method: HTTPMethod,
    url: str,
    *,
    provider: str,
    max_response_bytes: int = 16 * 1024 * 1024,
    chunk_size: int = 64 * 1024,
    **kwargs: Any,
) -> HttpResponse:
    request_id: str | None = None
    read_only = method == HTTPMethod.GET

    try:
        async with session.request(
            method,
            url,
            allow_redirects=False,
            raise_for_status=False,
            **kwargs,
        ) as response:
            request_id = response.headers.get("x-request-id")

            if not HTTPStatus.OK <= response.status < HTTPStatus.MULTIPLE_CHOICES:
                raise ProviderError(
                    provider,
                    classify_http_error(response.status, read_only=read_only),
                    status_code=response.status,
                    request_id=request_id,
                    retry_after=parse_retry_after(response.headers.get("Retry-After")),
                )

            body = bytearray()

            async for chunk in response.content.iter_chunked(chunk_size):
                body.extend(chunk)

                if len(body) > max_response_bytes:
                    raise ProviderError(
                        provider,
                        ProviderErrorType.INVALID_RESPONSE,
                        request_id=request_id,
                        code="response_too_large",
                    )

            return HttpResponse(body=bytes(body), request_id=request_id)

    except (TimeoutError, aiohttp.ClientError) as exc:
        raise ProviderError(
            provider,
            ProviderErrorType.UNAVAILABLE if read_only else ProviderErrorType.UNKNOWN,
            request_id=request_id,
            code=type(exc).__name__,
        ) from None


def classify_http_error(status: int, *, read_only: bool) -> ProviderErrorType:
    if status in _REJECTED_STATUS_CODES:
        return ProviderErrorType.REJECTED

    if read_only:
        if (
            status in {HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_EARLY, HTTPStatus.TOO_MANY_REQUESTS}
            or status >= HTTPStatus.INTERNAL_SERVER_ERROR
        ):
            return ProviderErrorType.UNAVAILABLE

        return ProviderErrorType.REJECTED

    return ProviderErrorType.UNKNOWN


def parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None

    try:
        seconds = int(value)
    except ValueError:
        return None

    return float(seconds) if seconds >= 0 else None


def decode_json(response: HttpResponse, *, provider: str) -> dict[str, Any]:
    try:
        data = json.loads(response.body, parse_float=Decimal)

        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")

        return data

    except (ValueError, UnicodeError):
        raise ProviderError(provider, ProviderErrorType.INVALID_RESPONSE, request_id=response.request_id) from None


__all__ = ["classify_http_error", "decode_json", "request"]
