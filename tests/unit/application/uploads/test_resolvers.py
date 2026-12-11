from datetime import timedelta

import pytest

from src.application.uploads.config import GiB, MiB, UploadConfig
from src.application.uploads.consts import MAX_MULTIPART_PARTS, MIN_MULTIPART_PART_SIZE
from src.application.uploads.resolvers import resolve_grant_ttl, resolve_part_size, resolve_upload_mode
from src.domain.uploads.exceptions import UploadExpiredError
from src.domain.uploads.types import UploadMode
from tests.support.factories.uploads import build_single_upload_session, fixed_now


@pytest.fixture
def config() -> UploadConfig:
    return UploadConfig()


@pytest.mark.parametrize(
    ("size_bytes", "expected_mode"),
    [
        (0, UploadMode.SINGLE),
        (32 * MiB - 1, UploadMode.SINGLE),
        (32 * MiB, UploadMode.MULTIPART),
        (64 * MiB, UploadMode.MULTIPART),
        (10 * GiB, UploadMode.MULTIPART),
    ],
)
def test_resolve_upload_mode_threshold(config, size_bytes, expected_mode):
    assert resolve_upload_mode(size_bytes, config) is expected_mode


def test_resolve_upload_mode_does_not_enforce_max_size(config):
    """Максимальный размер проверяется отдельно, здесь режим всё равно multipart."""
    huge = config.max_size_bytes + 1
    assert resolve_upload_mode(huge, config) is UploadMode.MULTIPART


def test_resolve_part_size_respects_config_minimum(config):
    assert resolve_part_size(1, config) == config.multipart_part_size_bytes
    assert resolve_part_size(1, config) >= MIN_MULTIPART_PART_SIZE


def test_resolve_part_size_respects_ten_thousand_parts_cap(config):
    size_bytes = 100 * GiB
    expected_floor = (size_bytes + MAX_MULTIPART_PARTS - 1) // MAX_MULTIPART_PARTS
    assert resolve_part_size(size_bytes, config) == max(
        MIN_MULTIPART_PART_SIZE,
        config.multipart_part_size_bytes,
        expected_floor,
    )


def test_resolve_grant_ttl_uses_shorter_session_remaining(config):
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now + timedelta(minutes=5))

    ttl = resolve_grant_ttl(session, config=config, now=now)

    assert ttl == 5 * 60


def test_resolve_grant_ttl_defaults_to_config_grant(config):
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now + timedelta(hours=1))

    ttl = resolve_grant_ttl(session, config=config, now=now)

    assert ttl == int(config.grant_ttl.total_seconds())


def test_resolve_grant_ttl_expired_session_raises(config):
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now)

    with pytest.raises(UploadExpiredError):
        resolve_grant_ttl(session, config=config, now=now)


def test_resolve_grant_ttl_past_expiry_raises(config):
    now = fixed_now()
    session = build_single_upload_session(now=now, expires_at=now - timedelta(seconds=1))

    with pytest.raises(UploadExpiredError):
        resolve_grant_ttl(session, config=config, now=now)
