from typing import Any

import asyncio
from http import HTTPMethod
from urllib.parse import quote

import aiohttp
from pydantic import ValidationError

from src.application.inference.http import decode_json, request
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.infra.providers.yandex_cloud.speechkit.config import SpeechKitConfig
from src.infra.providers.yandex_cloud.speechkit.consts import YANDEX_CLOUD_PROVIDER

from .dtos import Operation, RecognitionEvent
from .utils import iter_json_objects

_SUBMIT_CONNECT_TIMEOUT = 10
_POLL_CONNECT_TIMEOUT = 5


def _parse_operation(data: dict[str, Any], *, request_id: str | None) -> Operation:
    try:
        return Operation.model_validate(data)
    except ValidationError:
        raise ProviderError(YANDEX_CLOUD_PROVIDER, ProviderErrorType.INVALID_RESPONSE, request_id=request_id) from None


class SpeechKitClient:
    def __init__(self, config: SpeechKitConfig) -> None:
        self._config = config
        self._session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Api-Key {self._config.api_key.get_secret_value()}",
            "Accept": "application/json",
        }

        if self._config.folder_id is not None:
            headers["x-folder-id"] = self._config.folder_id

        return headers

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is not None and not self._session.closed:
            return self._session

        async with self._lock:
            if self._session is not None and not self._session.closed:
                return self._session

            connector = aiohttp.TCPConnector(
                limit=self._config.pool_limit,
                limit_per_host=self._config.limit_per_host,
                ttl_dns_cache=300,
            )
            self._session = aiohttp.ClientSession(connector=connector)
            return self._session

    async def submit(self, payload: dict[str, Any]) -> Operation:
        session = await self._get_session()
        timeout = aiohttp.ClientTimeout(total=self._config.submit_timeout, connect=_SUBMIT_CONNECT_TIMEOUT)

        response = await request(
            session,
            HTTPMethod.POST,
            f"{self._config.stt_url.rstrip('/')}/stt/v3/recognizeFileAsync",
            provider=YANDEX_CLOUD_PROVIDER,
            headers=self._headers(),
            json=payload,
            timeout=timeout,
        )

        return _parse_operation(decode_json(response, provider=YANDEX_CLOUD_PROVIDER), request_id=response.request_id)

    async def get_operation(self, operation_id: str) -> Operation:
        """"""

        session = await self._get_session()
        timeout = aiohttp.ClientTimeout(total=self._config.poll_timeout, connect=_POLL_CONNECT_TIMEOUT)

        response = await request(
            session,
            HTTPMethod.GET,
            f"{self._config.operations_url.rstrip('/')}/operations/{quote(operation_id, safe='')}",
            provider=YANDEX_CLOUD_PROVIDER,
            headers=self._headers(),
            timeout=timeout,
        )

        return _parse_operation(decode_json(response, provider=YANDEX_CLOUD_PROVIDER), request_id=operation_id)

    async def get_recognition(self, operation_id: str) -> tuple[RecognitionEvent, ...]:
        """"""

        session = await self._get_session()
        timeout = aiohttp.ClientTimeout(total=self._config.poll_timeout, connect=_POLL_CONNECT_TIMEOUT)

        response = await request(
            session,
            HTTPMethod.GET,
            f"{self._config.stt_url.rstrip('/')}/stt/v3/getRecognition",
            provider=YANDEX_CLOUD_PROVIDER,
            headers=self._headers(),
            params={"operation_id": operation_id},
            timeout=timeout,
        )

        try:
            events = []

            for obj in iter_json_objects(response.body):
                if "error" in obj:
                    raise ValueError("Recognition response contains an error")

                data = obj.get("result", obj)
                events.append(RecognitionEvent.model_validate(data))

            if not events:
                raise ValueError("Empty recognition response")

            return tuple(events)

        except (ValueError, ValidationError, UnicodeError):
            raise ProviderError(
                YANDEX_CLOUD_PROVIDER,
                ProviderErrorType.INVALID_RESPONSE,
                request_id=operation_id,
            ) from None

    async def close(self) -> None:
        async with self._lock:
            if self._session is not None and not self._session.closed:
                await self._session.close()
            self._session = None


__all__ = ["SpeechKitClient"]
