import asyncio
import base64
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus

import aiohttp
from pydantic import ValidationError

from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.infra.providers.yandex_cloud.ocr.config import YANDEX_PROVIDER, OcrModel, YandexOcrConfig
from src.infra.providers.yandex_cloud.ocr.dtos import RecognizeTextEnvelope, TextAnnotation, response_adapter

_MIME_TYPES = {"image/png": "PNG", "image/jpeg": "JPEG"}

_HTTP_STATUS_NETWORK_CONNECT_TIMEOUT = 599


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None

    value = value.strip()

    try:
        if value.isascii() and value.isdigit():
            return float(int(value))

        retry_at = parsedate_to_datetime(value)

        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)

        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())

    except (ValueError, TypeError, OverflowError):
        return None


def _build_http_error(response: aiohttp.ClientResponse) -> ProviderError:
    status = response.status
    request_id = response.headers.get("x-request-id")

    # noinspection PyUnreachableCode
    match status:
        case HTTPStatus.TOO_MANY_REQUESTS:
            error_type = ProviderErrorType.UNAVAILABLE
            code = "rate_limited"

        case HTTPStatus.UNAUTHORIZED:
            error_type = ProviderErrorType.REJECTED
            code = "authentication_failed"

        case HTTPStatus.FORBIDDEN:
            error_type = ProviderErrorType.REJECTED
            code = "permission_denied"

        case (
            HTTPStatus.BAD_REQUEST
            | HTTPStatus.NOT_FOUND
            | HTTPStatus.METHOD_NOT_ALLOWED
            | HTTPStatus.CONTENT_TOO_LARGE
            | HTTPStatus.UNSUPPORTED_MEDIA_TYPE
            | HTTPStatus.UNPROCESSABLE_ENTITY
        ):
            error_type = ProviderErrorType.REJECTED
            code = "request_rejected"

        case HTTPStatus.REQUEST_TIMEOUT:
            error_type = ProviderErrorType.UNKNOWN
            code = "provider_timeout"

        case _ if HTTPStatus.INTERNAL_SERVER_ERROR <= status < _HTTP_STATUS_NETWORK_CONNECT_TIMEOUT:
            error_type = ProviderErrorType.UNKNOWN
            code = "provider_error"

        case _ if HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES:
            error_type = ProviderErrorType.INVALID_RESPONSE
            code = "unexpected_success_status"

        case _:
            error_type = ProviderErrorType.UNKNOWN
            code = "unexpected_http_status"

    return ProviderError(
        YANDEX_PROVIDER,
        error_type,
        status_code=status,
        request_id=request_id,
        code=code,
        retry_after=(
            _parse_retry_after(response.headers.get("Retry-After")) if status == HTTPStatus.TOO_MANY_REQUESTS else None
        ),
    )


async def _read_response(response: aiohttp.ClientResponse, *, limit: int, chunk_size: int = 64 * 1024) -> bytearray:
    """Чтение содержимого ответа с ограничением размера."""

    request_id = response.headers.get("x-request-id")
    encoding = response.headers.get("Content-Encoding", "identity").strip().lower()

    if encoding != "identity":
        raise ProviderError(
            YANDEX_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            status_code=response.status,
            request_id=request_id,
            code="unsupported_content_encoding",
        )

    content_length = response.content_length

    if content_length is not None and content_length > limit:
        raise ProviderError(
            YANDEX_PROVIDER,
            ProviderErrorType.INVALID_RESPONSE,
            status_code=response.status,
            request_id=request_id,
            code="response_too_large",
        )

    body = bytearray()

    async for chunk in response.content.iter_chunked(chunk_size):
        if len(body) + len(chunk) > limit:
            raise ProviderError(
                YANDEX_PROVIDER,
                ProviderErrorType.INVALID_RESPONSE,
                status_code=response.status,
                request_id=request_id,
                code="response_too_large",
            )

        body.extend(chunk)

    return body


class YandexOcrClient:
    def __init__(self, config: YandexOcrConfig) -> None:
        self._config = config
        self._session: aiohttp.ClientSession | None = None

        self._slots = asyncio.BoundedSemaphore(config.max_concurrent_requests)
        self._session_lock = asyncio.Lock()
        self._rate_lock = asyncio.Lock()
        self._next_request_at = 0.0

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Api-Key {self._config.api_key.get_secret_value()}",
            "x-folder-id": self._config.folder_id,
            "x-data-logging-enabled": "false",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            async with self._session_lock:
                if self._session is not None and not self._session.closed:
                    return self._session

                connector = aiohttp.TCPConnector(
                    limit=self._config.max_concurrent_requests,
                    limit_per_host=self._config.max_concurrent_requests,
                    keepalive_timeout=30.0,
                    ttl_dns_cache=300,
                )
                timeout = aiohttp.ClientTimeout(
                    total=self._config.request_timeout,
                    connect=self._config.connect_timeout,
                    sock_connect=self._config.socket_connect_timeout,
                    sock_read=self._config.read_timeout,
                )
                self._session = aiohttp.ClientSession(
                    connector=connector,
                    timeout=timeout,
                    cookie_jar=aiohttp.DummyCookieJar(),
                    auto_decompress=False,
                )

        return self._session

    async def recognize(
        self,
        content: bytes,
        mime_type: str,
        *,
        model: OcrModel,
        languages: tuple[str, ...],
    ) -> tuple[TextAnnotation, str | None]:
        async with self._slots:
            payload: dict[str, object] = {
                "mimeType": _MIME_TYPES[mime_type],
                "languageCodes": list(languages),
                "model": model,
                "content": base64.b64encode(content).decode("ascii"),
            }

            await self._acquire_rate_slot()

            return await self._request(payload)

    async def _acquire_rate_slot(self) -> None:
        loop = asyncio.get_running_loop()

        async with self._rate_lock:
            delay = self._next_request_at - loop.time()

            if delay > 0:
                await asyncio.sleep(delay)

            self._next_request_at = loop.time() + 1 / self._config.requests_per_second

    async def _request(self, payload: dict[str, object]) -> tuple[TextAnnotation, str | None]:
        request_id: str | None = None
        status_code: int | None = None

        session = await self._get_session()

        try:
            async with session.post(
                self._config.endpoint,
                json=payload,
                headers=self._headers,
                allow_redirects=False,
                raise_for_status=False,
                auto_decompress=False,
            ) as response:
                status_code = response.status
                request_id = response.headers.get("x-request-id")

                if status_code != HTTPStatus.OK:
                    raise _build_http_error(response)

                body = await _read_response(response, limit=self._config.max_response_bytes)

        except (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch):
            raise ProviderError(YANDEX_PROVIDER, ProviderErrorType.REJECTED, code="tls_verification_failed") from None

        except aiohttp.ConnectionTimeoutError:
            raise ProviderError(YANDEX_PROVIDER, ProviderErrorType.UNAVAILABLE, code="connection_timeout") from None

        except aiohttp.ClientConnectorError:
            raise ProviderError(YANDEX_PROVIDER, ProviderErrorType.UNAVAILABLE, code="connection_failed") from None

        except TimeoutError:
            raise ProviderError(
                YANDEX_PROVIDER,
                ProviderErrorType.UNKNOWN,
                status_code=status_code,
                request_id=request_id,
                code="request_timeout",
            ) from None

        except aiohttp.ClientError:
            raise ProviderError(
                YANDEX_PROVIDER,
                ProviderErrorType.UNKNOWN,
                status_code=status_code,
                request_id=request_id,
                code="transport_error",
            ) from None

        try:
            parsed = response_adapter.validate_json(body)

        except ValidationError:
            raise ProviderError(
                YANDEX_PROVIDER,
                ProviderErrorType.INVALID_RESPONSE,
                status_code=status_code,
                request_id=request_id,
                code="invalid_response_schema",
            ) from None

        if isinstance(parsed, RecognizeTextEnvelope):
            annotation = parsed.result.text_annotation
        else:
            annotation = parsed.text_annotation

        return annotation, request_id


__all__ = ["YandexOcrClient"]
