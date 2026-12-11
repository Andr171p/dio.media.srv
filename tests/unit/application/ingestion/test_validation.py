"""Guarantees multipart upload part matching against completion intent."""

from __future__ import annotations

from datetime import datetime

import pytest
from ddf.application.storage import UploadedMultipartPart
from ddf.domain.exceptions import InvalidStateError

from src.application.ingestion.exceptions import (
    MissingUploadPartError,
    UploadPartMismatchError,
    UploadPartSizeMismatchError,
)
from src.application.ingestion.validation import validate_upload_parts
from src.domain.uploads.types import UploadStatus
from tests.support.factories.uploads import (
    build_open_multipart_session,
    build_upload_spec,
    fixed_now,
)


def _finalizing_multipart(
    *,
    size_bytes: int = 300,
    part_size_bytes: int = 100,
    etags: tuple[str, ...] = ("etag-1", "etag-2", "etag-3"),
    now: datetime | None = None,
):
    now = now or fixed_now()
    session = build_open_multipart_session(
        now=now,
        size_bytes=size_bytes,
        part_size_bytes=part_size_bytes,
        spec=build_upload_spec(size_bytes=size_bytes),
    )
    parts = tuple((index, etag) for index, etag in enumerate(etags, start=1))
    session.request_completion(parts=parts, now=now)
    assert session.status is UploadStatus.FINALIZING
    return session


def _matching_uploaded_parts(session, *, size_override: dict[int, int] | None = None):
    size_override = size_override or {}
    uploaded = []
    for number, etag in session.completion_parts:
        from src.domain.uploads.logic import calculate_expected_part_size

        size = size_override.get(number, calculate_expected_part_size(session, number))
        uploaded.append(UploadedMultipartPart(part_number=number, etag=etag, size_bytes=size))
    return uploaded


def test_all_multipart_parts_match_intent():
    session = _finalizing_multipart()

    validate_upload_parts(session, _matching_uploaded_parts(session))


def test_missing_actual_part_raises():
    session = _finalizing_multipart()
    uploaded = _matching_uploaded_parts(session)[:2]

    with pytest.raises(MissingUploadPartError) as exc_info:
        validate_upload_parts(session, uploaded)

    assert exc_info.value.part_number == 3


def test_etag_mismatch_raises():
    session = _finalizing_multipart()
    uploaded = _matching_uploaded_parts(session)
    uploaded[1] = UploadedMultipartPart(part_number=2, etag="wrong-etag", size_bytes=uploaded[1].size_bytes)

    with pytest.raises(UploadPartMismatchError) as exc_info:
        validate_upload_parts(session, uploaded)

    assert exc_info.value.part_number == 2
    assert exc_info.value.expected_etag == "etag-2"
    assert exc_info.value.actual_etag == "wrong-etag"


def test_quoted_storage_etags_match_unquoted_completion():
    session = _finalizing_multipart()
    uploaded = _matching_uploaded_parts(session)
    uploaded = [
        UploadedMultipartPart(part_number=p.part_number, etag=f'"{p.etag}"', size_bytes=p.size_bytes) for p in uploaded
    ]
    validate_upload_parts(session, uploaded)


def test_part_size_mismatch_raises():
    session = _finalizing_multipart()
    uploaded = _matching_uploaded_parts(session, size_override={2: 50})

    with pytest.raises(UploadPartSizeMismatchError) as exc_info:
        validate_upload_parts(session, uploaded)

    assert exc_info.value.part_number == 2
    assert exc_info.value.expected_size == 100
    assert exc_info.value.actual_size == 50


def test_last_part_size_mismatch_raises():
    session = _finalizing_multipart(size_bytes=250, part_size_bytes=100)
    # parts: 100, 100, 50
    uploaded = _matching_uploaded_parts(session, size_override={3: 100})

    with pytest.raises(UploadPartSizeMismatchError) as exc_info:
        validate_upload_parts(session, uploaded)

    assert exc_info.value.part_number == 3
    assert exc_info.value.expected_size == 50


def test_missing_completion_intent_raises():
    session = build_open_multipart_session(size_bytes=300, part_size_bytes=100)
    uploaded = [
        UploadedMultipartPart(part_number=1, etag="etag-1", size_bytes=100),
        UploadedMultipartPart(part_number=2, etag="etag-2", size_bytes=100),
        UploadedMultipartPart(part_number=3, etag="etag-3", size_bytes=100),
    ]

    with pytest.raises(InvalidStateError, match="Missing completion intent"):
        validate_upload_parts(session, uploaded)
