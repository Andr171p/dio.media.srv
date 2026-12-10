"""Guarantees upload completion request and finalize invariants."""

from __future__ import annotations

import pytest

from src.domain.uploads.events import UploadCompletionRequested
from src.domain.uploads.exceptions import (
    InvalidUploadPartsError,
    UnexpectedUploadPartsError,
    UploadCompletionConflictError,
)
from src.domain.uploads.types import UploadStatus
from tests.support.factories.uploads import (
    DEFAULT_PART_SIZE,
    build_multipart_upload_session,
    build_open_multipart_session,
    build_open_single_session,
    fixed_now,
)


def test_request_completion_single_with_empty_parts():
    now = fixed_now()
    session = build_open_single_session(now=now)

    accepted = session.request_completion(parts=(), now=now)

    assert accepted is True
    assert session.status is UploadStatus.FINALIZING
    assert session.completion_parts == ()
    events = list(session.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], UploadCompletionRequested)


def test_request_completion_single_rejects_parts():
    now = fixed_now()
    session = build_open_single_session(now=now)

    with pytest.raises(UnexpectedUploadPartsError):
        session.request_completion(parts=((1, "etag-1"),), now=now)


def test_request_completion_multipart_persists_sorted_parts():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    parts = ((3, "etag-3"), (1, "etag-1"), (2, "etag-2"))

    accepted = session.request_completion(parts=parts, now=now)

    assert accepted is True
    assert session.completion_parts == ((1, "etag-1"), (2, "etag-2"), (3, "etag-3"))


def test_request_completion_idempotent_same_parts_finalizing():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    parts = ((1, "etag-1"), (2, "etag-2"), (3, "etag-3"))
    session.request_completion(parts=parts, now=now)
    list(session.collect_events())

    accepted = session.request_completion(parts=parts, now=now)

    assert accepted is False
    assert list(session.collect_events()) == []


def test_request_completion_idempotent_same_parts_completed():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    parts = ((1, "etag-1"), (2, "etag-2"), (3, "etag-3"))
    session.request_completion(parts=parts, now=now)
    session.complete(now=now)

    accepted = session.request_completion(parts=parts, now=now)

    assert accepted is False


def test_request_completion_conflict_when_parts_differ():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    session.request_completion(parts=((1, "etag-1"), (2, "etag-2"), (3, "etag-3")), now=now)

    with pytest.raises(UploadCompletionConflictError):
        session.request_completion(parts=((1, "etag-1"), (2, "etag-other"), (3, "etag-3")), now=now)


@pytest.mark.parametrize(
    "parts",
    [
        ((1, "etag-1"), (2, "etag-2")),
        ((1, ""), (2, "etag-2"), (3, "etag-3")),
        ((1, "etag-1"), (3, "etag-3"), (4, "etag-4")),
    ],
)
def test_request_completion_multipart_invalid_parts(parts):
    now = fixed_now()
    session = build_open_multipart_session(now=now)

    with pytest.raises(InvalidUploadPartsError):
        session.request_completion(parts=parts, now=now)


def test_complete_after_request_completion():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    session.request_completion(
        parts=((1, "etag-1"), (2, "etag-2"), (3, "etag-3")),
        now=now,
    )

    session.complete(now=now)

    assert session.status is UploadStatus.COMPLETED
    assert session.completed_at == now


def test_part_order_normalization_on_repeat():
    """Повторный запрос с той же частями в другом порядке не конфликтует."""
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    ordered = ((1, "etag-1"), (2, "etag-2"), (3, "etag-3"))
    session.request_completion(parts=ordered, now=now)

    accepted = session.request_completion(parts=((2, "etag-2"), (3, "etag-3"), (1, "etag-1")), now=now)

    assert accepted is False


def test_multipart_part_count_for_completion():
    session = build_multipart_upload_session(part_size_bytes=DEFAULT_PART_SIZE, size_bytes=DEFAULT_PART_SIZE * 2 + 1)
    assert session.part_count == 3
