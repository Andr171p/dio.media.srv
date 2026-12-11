"""Guarantees upload session open, abort, expire, and complete transitions."""

from __future__ import annotations

from datetime import timedelta

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.uploads.exceptions import UploadExpiredError
from src.domain.uploads.types import UploadStatus
from tests.support.factories.uploads import (
    build_expired_initializing_session,
    build_multipart_upload_session,
    build_open_multipart_session,
    build_open_single_session,
    build_single_upload_session,
    build_upload_target,
    fixed_now,
    open_multipart_session,
    open_single_session,
)


def test_open_single_upload():
    now = fixed_now()
    session = build_single_upload_session(now=now)
    target = build_upload_target(provider_upload_id=None)

    session.open(target=target, now=now)

    assert session.status is UploadStatus.OPEN
    assert session.target is target


def test_open_multipart_requires_provider_upload_id():
    now = fixed_now()
    session = build_multipart_upload_session(now=now)
    target = build_upload_target(provider_upload_id=None)

    with pytest.raises(InvalidStateError, match="provider upload ID"):
        session.open(target=target, now=now)


def test_open_multipart_success():
    session = build_multipart_upload_session()
    open_multipart_session(session)

    assert session.status is UploadStatus.OPEN
    assert session.target is not None
    assert session.target.provider_upload_id is not None


def test_open_single_rejects_provider_upload_id():
    now = fixed_now()
    session = build_single_upload_session(now=now)
    target = build_upload_target(provider_upload_id="unexpected")

    with pytest.raises(InvalidStateError, match="Single upload cannot"):
        session.open(target=target, now=now)


def test_open_expired_session_raises():
    now = fixed_now()
    session = build_expired_initializing_session(now=now)
    target = build_upload_target()

    with pytest.raises(UploadExpiredError):
        session.open(target=target, now=now)


@pytest.mark.parametrize(
    "status",
    [UploadStatus.FINALIZING, UploadStatus.COMPLETED, UploadStatus.ABORTED, UploadStatus.EXPIRED, UploadStatus.FAILED],
)
def test_abort_forbidden_from_terminal_or_late_states(status):
    session = build_single_upload_session(status=status)

    with pytest.raises(InvalidStateError, match="cannot be aborted"):
        session.abort()


def test_abort_open_session():
    session = build_open_single_session()
    session.abort()
    assert session.status is UploadStatus.ABORTED


def test_abort_finalizing_forbidden():
    session = build_open_multipart_session()
    session.status = UploadStatus.FINALIZING

    with pytest.raises(InvalidStateError, match="cannot be aborted"):
        session.abort()


def test_expire_open_session():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now - timedelta(seconds=1)

    session.expire(now=now)

    assert session.status is UploadStatus.EXPIRED


def test_expire_before_expiry_forbidden():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))

    with pytest.raises(InvalidStateError, match="has not expired"):
        session.expire(now=now)


@pytest.mark.parametrize(
    "status",
    [UploadStatus.FINALIZING, UploadStatus.COMPLETED, UploadStatus.ABORTED, UploadStatus.FAILED],
)
def test_expire_forbidden_outside_initializing_or_open(status):
    from src.domain.uploads.exceptions import InvalidUploadStateError

    now = fixed_now()
    session = build_single_upload_session(status=status, now=now, expires_at=now - timedelta(seconds=1))

    with pytest.raises(InvalidUploadStateError):
        session.expire(now=now)


def test_complete_from_finalizing():
    now = fixed_now()
    session = build_open_multipart_session(now=now)
    session.status = UploadStatus.FINALIZING
    session.completion_parts = ((1, "etag-1"), (2, "etag-2"), (3, "etag-3"))

    session.complete(now=now)

    assert session.status is UploadStatus.COMPLETED
    assert session.completed_at == now


@pytest.mark.parametrize(
    "status",
    [UploadStatus.INITIALIZING, UploadStatus.OPEN, UploadStatus.COMPLETED, UploadStatus.ABORTED],
)
def test_complete_invalid_status(status):
    session = build_single_upload_session(status=status)

    with pytest.raises(InvalidStateError):
        session.complete(now=fixed_now())


@pytest.mark.parametrize(
    ("from_status", "should_fail"),
    [
        (UploadStatus.INITIALIZING, False),
        (UploadStatus.FINALIZING, False),
        (UploadStatus.OPEN, True),
        (UploadStatus.COMPLETED, True),
        (UploadStatus.ABORTED, True),
        (UploadStatus.EXPIRED, True),
        (UploadStatus.FAILED, True),
    ],
)
def test_fail_transition_matrix(from_status, should_fail):
    session = build_single_upload_session(status=from_status)

    if should_fail:
        with pytest.raises(InvalidStateError, match="cannot be marked as failed"):
            session.fail()
    else:
        session.fail()
        assert session.status is UploadStatus.FAILED


def test_ensure_open_returns_target():
    now = fixed_now()
    session = build_open_single_session(now=now)

    target = session.ensure_open(now=now)

    assert target is session.target
