"""HTTP client for Media public APIs used by e2e/load helpers."""

from __future__ import annotations

from http import HTTPStatus
from uuid import UUID, uuid4

import httpx

from tests.support.clients.eventually import eventually

TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


class MediaClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        headers: dict[str, str],
        prefix: str = "/api/user/v1",
    ) -> None:
        self._client = client
        self._headers = headers
        self._prefix = prefix.rstrip("/")

    def _url(self, path: str) -> str:
        return f"{self._prefix}{path}"

    async def upload_asset(
        self,
        content: bytes,
        *,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
    ) -> dict:
        upload_id = uuid4()
        prepare = await self._client.put(
            self._url(f"/uploads/{upload_id}"),
            headers=self._headers,
            json={
                "filename": filename,
                "sizeBytes": len(content),
                "contentType": content_type,
            },
        )
        assert prepare.status_code == HTTPStatus.CREATED, prepare.text
        grant = prepare.json()["grant"]
        put = await self._client.put(
            grant["url"],
            content=content,
            headers={"Content-Type": grant["headers"]["Content-Type"]},
        )
        assert put.status_code in {HTTPStatus.OK, HTTPStatus.NO_CONTENT}, put.text
        complete = await self._client.post(
            self._url(f"/uploads/{upload_id}/complete"),
            headers=self._headers,
            json={"parts": []},
        )
        assert complete.status_code == HTTPStatus.OK, complete.text
        body = complete.json()
        return {"upload_id": upload_id, "id": UUID(str(body["assetId"])), "raw": body}

    async def get_asset(self, asset_id: UUID) -> dict:
        response = await self._client.get(self._url(f"/assets/{asset_id}"), headers=self._headers)
        assert response.status_code == HTTPStatus.OK, response.text
        return response.json()

    async def wait_for_asset_ready(self, asset_id: UUID, *, timeout: float = 90.0) -> dict:
        return await eventually(
            lambda: self.get_asset(asset_id),
            lambda body: body["status"] == "ready",
            timeout=timeout,
        )

    async def wait_for_asset_status(self, asset_id: UUID, status: str, *, timeout: float = 90.0) -> dict:
        return await eventually(
            lambda: self.get_asset(asset_id),
            lambda body: body["status"] == status,
            timeout=timeout,
        )

    async def create_processing_job(
        self,
        asset_id: UUID,
        *,
        operation: str = "transcribe",
        params: dict | None = None,
        schema_version: int = 1,
    ) -> dict:
        response = await self._client.post(
            self._url(f"/assets/{asset_id}/processing-jobs"),
            headers=self._headers,
            json={
                "operation": operation,
                "schemaVersion": schema_version,
                "params": params or {"profile": "fast", "language": "ru"},
            },
        )
        assert response.status_code in {HTTPStatus.OK, HTTPStatus.CREATED, HTTPStatus.ACCEPTED}, response.text
        return response.json()

    async def get_processing_job(self, asset_id: UUID, job_id: UUID) -> dict:
        response = await self._client.get(
            self._url(f"/assets/{asset_id}/processing-jobs/{job_id}"),
            headers=self._headers,
        )
        assert response.status_code == HTTPStatus.OK, response.text
        return response.json()

    async def cancel_processing_job(self, asset_id: UUID, job_id: UUID) -> dict:
        response = await self._client.post(
            self._url(f"/assets/{asset_id}/processing-jobs/{job_id}/cancel"),
            headers=self._headers,
        )
        assert response.status_code in {HTTPStatus.OK, HTTPStatus.ACCEPTED}, response.text
        return response.json()

    async def wait_for_processing(
        self,
        asset_id: UUID,
        job_id: UUID,
        *,
        timeout: float = 120.0,
    ) -> dict:
        job = await eventually(
            lambda: self.get_processing_job(asset_id, job_id),
            lambda body: body["status"] in TERMINAL_JOB_STATUSES,
            timeout=timeout,
        )
        return job

    async def download_asset_bytes(self, asset_id: UUID) -> bytes:
        response = await self._client.post(
            self._url(f"/assets/{asset_id}/download"),
            headers=self._headers,
            json={},
        )
        assert response.status_code == HTTPStatus.OK, response.text
        url = response.json()["url"]
        fetched = await self._client.get(url)
        assert fetched.status_code == HTTPStatus.OK, fetched.text
        return fetched.content

    async def delete_asset(self, asset_id: UUID, *, expect_status: int | None = None) -> httpx.Response:
        response = await self._client.delete(self._url(f"/assets/{asset_id}"), headers=self._headers)
        if expect_status is not None:
            assert response.status_code == expect_status, response.text
        else:
            assert response.status_code in {
                HTTPStatus.OK,
                HTTPStatus.ACCEPTED,
                HTTPStatus.NO_CONTENT,
            }, response.text
        return response


__all__ = ["TERMINAL_JOB_STATUSES", "MediaClient"]
