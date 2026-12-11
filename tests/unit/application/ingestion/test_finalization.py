"""Guarantees upload finalization against storage metadata and session state."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from ddf.application.exceptions import NotFoundError
from ddf.application.storage import ObjectMeta
from ddf.domain.exceptions import InvalidStateError

from src.application.ingestion.exceptions import (
    UploadFinalizationUncertainError,
    UploadSizeMismatchError,
)
from src.application.ingestion.finalization import finalize_upload, find_completed_object
from src.domain.uploads.types import UploadStatus
from tests.support.factories.uploads import (
    build_open_multipart_session,
    build_open_single_session,
    build_upload_spec,
    fixed_now,
)


def _object_meta(*, size: int, content_type: str = "application/octet-stream", version_id: str | None = "v1"):
    return ObjectMeta(
        size=size,
        content_type=content_type,
        last_modified=datetime(2026, 6, 1, tzinfo=UTC),
        version_id=version_id,
    )


@pytest.mark.asyncio
async def test_finalize_single_upload_returns_immutable_blob_ref():
    now = fixed_now()
    session = build_open_single_session(now=now, spec=build_upload_spec(size_bytes=1024))
    session.request_completion(parts=(), now=now)
    storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(size=1024, version_id="ver-123")

    result = await finalize_upload(session, storage=storage, multipart_storage=AsyncMock())

    assert result.size_bytes == 1024
    assert result.blob.key == session.target.blob.key
    assert result.blob.version_id == "ver-123"
    assert result.blob.storage_id == session.target.blob.storage_id


@pytest.mark.asyncio
async def test_finalize_rejects_size_mismatch():
    now = fixed_now()
    session = build_open_single_session(now=now, spec=build_upload_spec(size_bytes=1024))
    session.request_completion(parts=(), now=now)
    storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(size=2048, version_id="ver-123")

    with pytest.raises(UploadSizeMismatchError) as exc_info:
        await finalize_upload(session, storage=storage, multipart_storage=AsyncMock())

    assert exc_info.value.expected == 1024
    assert exc_info.value.actual == 2048


@pytest.mark.parametrize("version_id", [None, "null"])
@pytest.mark.asyncio
async def test_finalize_rejects_missing_or_null_version_id(version_id):
    now = fixed_now()
    session = build_open_single_session(now=now, spec=build_upload_spec(size_bytes=1024))
    session.request_completion(parts=(), now=now)
    storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(size=1024, version_id=version_id)

    with pytest.raises(InvalidStateError, match="immutable object version"):
        await finalize_upload(session, storage=storage, multipart_storage=AsyncMock())


@pytest.mark.asyncio
async def test_find_completed_object_returns_matching_meta():
    now = fixed_now()
    session = build_open_single_session(now=now, spec=build_upload_spec(size_bytes=1024))
    session.status = UploadStatus.FINALIZING
    storage = AsyncMock()
    meta = _object_meta(size=1024, content_type=session.spec.content_type, version_id="v9")
    storage.get_metadata.return_value = meta

    found = await find_completed_object(session, storage=storage)

    assert found is meta


@pytest.mark.asyncio
async def test_find_completed_object_absent_returns_none():
    session = build_open_single_session(spec=build_upload_spec(size_bytes=1024))
    storage = AsyncMock()
    storage.get_metadata.side_effect = NotFoundError("missing")

    assert await find_completed_object(session, storage=storage) is None


@pytest.mark.asyncio
async def test_find_completed_object_size_mismatch_is_uncertain():
    session = build_open_single_session(spec=build_upload_spec(size_bytes=1024))
    storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(
        size=999,
        content_type=session.spec.content_type,
        version_id="v1",
    )

    with pytest.raises(UploadFinalizationUncertainError):
        await find_completed_object(session, storage=storage)


@pytest.mark.asyncio
async def test_find_completed_object_content_type_mismatch_is_uncertain():
    """Recovery must not accept an object that only matches by key/size loosely."""
    session = build_open_single_session(
        spec=build_upload_spec(size_bytes=1024, content_type="image/jpeg"),
    )
    storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(
        size=1024,
        content_type="application/octet-stream",
        version_id="v1",
    )

    with pytest.raises(UploadFinalizationUncertainError):
        await find_completed_object(session, storage=storage)


@pytest.mark.asyncio
async def test_finalize_multipart_uses_existing_completed_object():
    now = fixed_now()
    session = build_open_multipart_session(
        now=now,
        size_bytes=300,
        part_size_bytes=100,
        spec=build_upload_spec(size_bytes=300),
    )
    session.request_completion(
        parts=((1, "e1"), (2, "e2"), (3, "e3")),
        now=now,
    )
    storage = AsyncMock()
    multipart_storage = AsyncMock()
    storage.get_metadata.return_value = _object_meta(
        size=300,
        content_type=session.spec.content_type,
        version_id="recovered-v1",
    )

    result = await finalize_upload(session, storage=storage, multipart_storage=multipart_storage)

    assert result.blob.version_id == "recovered-v1"
    multipart_storage.list_multipart_parts.assert_not_awaited()
    multipart_storage.complete_multipart_upload.assert_not_awaited()
