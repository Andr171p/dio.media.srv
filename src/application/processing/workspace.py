"""Эфемерный S3-scratch processing job: ``processing/{job_id}/``."""

from __future__ import annotations

from typing import cast

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from uuid import UUID

from ddf.application.storage import MultipartStorage, VersionedStorage

from src.application.deletion.exceptions import StorageCleanupIncompleteError


def processing_workspace_prefix(job_id: UUID) -> str:
    return f"processing/{job_id}/"


async def _take[T](source: AsyncIterator[T], *, limit: int) -> list[T]:
    items: list[T] = []
    async with aclosing(cast(AsyncGenerator[T], source)):
        async for item in source:
            items.append(item)
            if len(items) >= limit:
                break
    return items


async def purge_processing_workspace(
    job_id: UUID,
    *,
    storage: VersionedStorage,
    multipart_storage: MultipartStorage,
    batch_size: int = 100,
    max_rounds: int = 50,
) -> None:
    """Удаляет все версии и multipart-загрузки под ``processing/{job_id}/``.

    Идемпотентно: пустой prefix — no-op. При несходимости - ``StorageCleanupIncompleteError``.
    """

    if batch_size <= 0 or max_rounds <= 0:
        raise ValueError("Cleanup limits must be positive.")

    prefix = processing_workspace_prefix(job_id)

    for _ in range(max_rounds):
        uploads = await _take(multipart_storage.list_multipart_uploads(prefix=prefix), limit=batch_size)
        for upload in uploads:
            if upload.key.startswith(prefix):
                await multipart_storage.abort_multipart_upload(storage_key=upload.key, upload_id=upload.upload_id)

        versions = await _take(storage.list_object_versions(prefix=prefix), limit=batch_size)
        for version in versions:
            if version.key.startswith(prefix):
                await storage.delete(storage_key=version.key, version_id=version.version_id)

        if not uploads and not versions:
            return

    raise StorageCleanupIncompleteError(f"Processing workspace cleanup did not converge for job {job_id}.")


__all__ = ["processing_workspace_prefix", "purge_processing_workspace"]
