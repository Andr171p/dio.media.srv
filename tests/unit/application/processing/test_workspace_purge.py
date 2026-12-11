"""purge_processing_workspace removes all versions under processing/{job_id}/."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from ddf.application.storage import MultipartUploadMeta, ObjectVersion

from src.application.processing.workspace import processing_workspace_prefix, purge_processing_workspace


class _FakeStorage:
    def __init__(self, versions: list[ObjectVersion], uploads: list[MultipartUploadMeta] | None = None) -> None:
        self.versions = list(versions)
        self.uploads = list(uploads or [])
        self.deleted: list[tuple[str, str | None]] = []
        self.aborted: list[tuple[str, str]] = []

    async def list_object_versions(self, *, prefix: str) -> AsyncIterator[ObjectVersion]:
        for item in list(self.versions):
            if item.key.startswith(prefix):
                yield item

    async def delete(self, storage_key: str, *, version_id: str | None = None) -> None:
        self.deleted.append((storage_key, version_id))
        self.versions = [
            item
            for item in self.versions
            if not (item.key == storage_key and (version_id is None or item.version_id == version_id))
        ]

    async def list_multipart_uploads(self, *, prefix: str) -> AsyncIterator[MultipartUploadMeta]:
        for item in list(self.uploads):
            if item.key.startswith(prefix):
                yield item

    async def abort_multipart_upload(self, storage_key: str, upload_id: str) -> None:
        self.aborted.append((storage_key, upload_id))
        self.uploads = [item for item in self.uploads if not (item.key == storage_key and item.upload_id == upload_id)]


@pytest.mark.asyncio
async def test_purge_processing_workspace_deletes_prefix_objects() -> None:
    job_id = uuid4()
    prefix = processing_workspace_prefix(job_id)
    other = f"processing/{uuid4()}/audio/x.flac"
    storage = _FakeStorage(
        [
            ObjectVersion(key=f"{prefix}audio/a/chunks/000000.flac", version_id="v1"),
            ObjectVersion(key=f"{prefix}result/transcript.json", version_id="v2"),
            ObjectVersion(key=other, version_id="v3"),
        ]
    )

    await purge_processing_workspace(job_id, storage=storage, multipart_storage=storage)

    assert {(key, version) for key, version in storage.deleted} == {
        (f"{prefix}audio/a/chunks/000000.flac", "v1"),
        (f"{prefix}result/transcript.json", "v2"),
    }
    assert [item.key for item in storage.versions] == [other]
