import math
from http import HTTPStatus

from openai import APIConnectionError, APIStatusError, APITimeoutError

from src.application.inference.provider_errors import ProviderError, ProviderErrorType

from .config import AITUNNEL_PROVIDER

_REJECTED_STATUSES = frozenset(
    {
        HTTPStatus.BAD_REQUEST,
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.PAYMENT_REQUIRED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.METHOD_NOT_ALLOWED,
        HTTPStatus.CONTENT_TOO_LARGE,
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    }
)


def _parse_retry_after(raw: str | None) -> float | None:
    if raw is None:
        return None

    try:
        delay = float(raw)
    except ValueError:
        return None

    if not math.isfinite(delay) or delay < 0:
        return None

    return delay


def to_provider_error(error: APIConnectionError | APIStatusError) -> ProviderError:
    if isinstance(error, APIStatusError):
        status = error.status_code
        headers = error.response.headers

        if status in _REJECTED_STATUSES:
            error_type = ProviderErrorType.REJECTED
            code = "request_rejected"

        elif status == HTTPStatus.TOO_MANY_REQUESTS:
            error_type = ProviderErrorType.UNAVAILABLE
            code = "rate_limited"

        else:
            error_type = ProviderErrorType.UNKNOWN
            code = "unexpected_http_status"

        return ProviderError(
            AITUNNEL_PROVIDER,
            error_type,
            status_code=status,
            request_id=headers.get("x-request-id"),
            retry_after=_parse_retry_after(headers.get("retry-after")),
            code=code,
        )

    return ProviderError(
        AITUNNEL_PROVIDER,
        ProviderErrorType.UNKNOWN,
        code="request_timeout" if isinstance(error, APITimeoutError) else "connection_error",
    )


__all__ = ["to_provider_error"]
