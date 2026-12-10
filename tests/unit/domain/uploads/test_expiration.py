"""Guarantees upload expiration timing and idempotency."""

from __future__ import annotations

from datetime import timedelta

import pytest
from ddf.domain.exceptions import InvalidStateError

from src.domain.uploads.events import UploadExpired
from src.domain.uploads.exceptions import InvalidUploadStateError, UploadExpiredError
from src.domain.uploads.types import UploadStatus
from tests.support.factories.uploads import (
    build_open_single_session,
    build_single_upload_session,
    build_upload_target,
    fixed_now,
)


def test_expire_initializing_when_ttl_elapsed():
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now - timedelta(seconds=1))

    changed = session.expire(now=now)

    assert changed is True
    assert session.status is UploadStatus.EXPIRED
    events = list(session.collect_events())
    assert len(events) == 1
    assert isinstance(events[0], UploadExpired)
    assert events[0].upload_id == session.id
    assert events[0].asset_id == session.asset_id
    assert events[0].occurred_on == now


def test_expire_open_when_ttl_elapsed():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now - timedelta(seconds=1)

    changed = session.expire(now=now)

    assert changed is True
    assert session.status is UploadStatus.EXPIRED


def test_expire_open_when_ttl_not_elapsed_forbidden():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))

    with pytest.raises(InvalidUploadStateError, match="has not expired"):
        session.expire(now=now)

    assert session.status is UploadStatus.OPEN


def test_expire_when_now_equals_expires_at():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now

    assert session.is_expired(now=now) is True
    assert session.expire(now=now) is True
    assert session.status is UploadStatus.EXPIRED


def test_finalizing_with_elapsed_ttl_is_not_expired_by_expire():
    now = fixed_now()
    session = build_open_single_session(now=now)
    session.status = UploadStatus.FINALIZING
    session.expires_at = now - timedelta(hours=1)

    with pytest.raises(InvalidUploadStateError):
        session.expire(now=now)

    assert session.status is UploadStatus.FINALIZING


def test_completed_with_elapsed_ttl_is_not_expired_by_expire():
    now = fixed_now()
    session = build_open_single_session(now=now)
    session.status = UploadStatus.COMPLETED
    session.expires_at = now - timedelta(hours=1)

    with pytest.raises(InvalidUploadStateError):
        session.expire(now=now)

    assert session.status is UploadStatus.COMPLETED


def test_expire_idempotent_when_already_expired():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now - timedelta(seconds=1)
    assert session.expire(now=now) is True
    list(session.collect_events())

    assert session.expire(now=now) is False
    assert list(session.collect_events()) == []
    assert session.status is UploadStatus.EXPIRED


def test_reopen_expired_session_forbidden():
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now - timedelta(seconds=1))
    session.expire(now=now)

    with pytest.raises(InvalidStateError, match="expected 'initializing'"):
        session.open(target=build_upload_target(), now=now)


def test_complete_expired_session_forbidden():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now - timedelta(seconds=1)
    session.expire(now=now)

    with pytest.raises(InvalidStateError, match="expected 'finalizing'"):
        session.complete(now=now)


def test_ensure_open_on_expired_clock_raises():
    now = fixed_now()
    session = build_open_single_session(now=now, expires_at=now + timedelta(hours=1))
    session.expires_at = now

    with pytest.raises(UploadExpiredError):
        session.ensure_open(now=now)
