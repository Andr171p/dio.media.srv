"""run_id audio prefix GC keeps current prepare, drops sibling runs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from ddf.application.storage import ObjectVersion

from src.application.transcription.preparation import (
    _audio_root_for,
    _delete_other_audio_run_prefixes,
    _storage_prefix_for,
)


class _FakeVersionedStorage:
    def __init__(self, versions: list[ObjectVersion]) -> None:
        self.versions = list(versions)
        self.deleted: list[tuple[str, str | None]] = []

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


@pytest.mark.asyncio
async def test_delete_other_audio_run_prefixes_keeps_current_run() -> None:
    job_id = uuid4()
    keep = uuid4()
    stale = uuid4()
    root = _audio_root_for(job_id)

    storage = _FakeVersionedStorage(
        [
            ObjectVersion(key=f"{root}{stale}/chunks/000000.flac", version_id="v1"),
            ObjectVersion(key=f"{root}{stale}/chunks/000001.flac", version_id="v2"),
            ObjectVersion(key=f"{_storage_prefix_for(job_id, keep)}chunks/000000.flac", version_id="v3"),
        ]
    )

    await _delete_other_audio_run_prefixes(storage, job_id, keep=keep)

    assert storage.deleted == [
        (f"{root}{stale}/chunks/000000.flac", "v1"),
        (f"{root}{stale}/chunks/000001.flac", "v2"),
    ]
    assert [item.key for item in storage.versions] == [
        f"{_storage_prefix_for(job_id, keep)}chunks/000000.flac",
    ]


@pytest.mark.asyncio
async def test_delete_other_audio_run_prefixes_batches_until_empty() -> None:
    job_id = uuid4()
    keep = uuid4()
    root = _audio_root_for(job_id)
    stale_keys = [f"{root}{uuid4()}/chunks/{index:06d}.flac" for index in range(5)]

    storage = _FakeVersionedStorage(
        [ObjectVersion(key=key, version_id=f"v{i}") for i, key in enumerate(stale_keys)]
        + [ObjectVersion(key=f"{_storage_prefix_for(job_id, keep)}chunks/000000.flac", version_id="keep")]
    )

    await _delete_other_audio_run_prefixes(storage, job_id, keep=keep, batch_size=2)

    assert len(storage.deleted) == 5
    assert all(not key.startswith(f"{root}{keep}/") for key, _ in storage.deleted)
    assert len(storage.versions) == 1


@pytest.mark.asyncio
async def test_storage_prefix_embeds_run_id() -> None:
    job_id = UUID("11111111-1111-1111-1111-111111111111")
    run_id = UUID("22222222-2222-2222-2222-222222222222")
    assert _storage_prefix_for(job_id, run_id) == (
        "processing/11111111-1111-1111-1111-111111111111/audio/"
        "22222222-2222-2222-2222-222222222222/"
    )
