from uuid import uuid4

import pytest
from ddf.application.storage import ContentDisposition

from src.application.assets.access import ensure_scope_access
from src.application.assets.config import DEFAULT_INLINE_CONTENT_TYPES, DownloadConfig
from src.application.assets.queries import _resolve_content_disposition
from src.application.auth import PermissionDeniedError
from tests.support.factories.assets import build_asset_scope
from tests.support.factories.auth import STUB_ORGANIZATION_ID, build_auth_user, build_service_auth


@pytest.mark.parametrize("content_type", sorted(DEFAULT_INLINE_CONTENT_TYPES))
def test_resolve_content_disposition_inline_allowlisted(content_type):
    config = DownloadConfig()

    result = _resolve_content_disposition(
        ContentDisposition.INLINE,
        content_type=content_type,
        config=config,
    )

    assert result is ContentDisposition.INLINE


def test_resolve_content_disposition_inline_not_allowlisted_falls_back_to_attachment():
    config = DownloadConfig()

    result = _resolve_content_disposition(
        ContentDisposition.INLINE,
        content_type="application/pdf",
        config=config,
    )

    assert result is ContentDisposition.ATTACHMENT


def test_resolve_content_disposition_attachment_unchanged():
    config = DownloadConfig()

    result = _resolve_content_disposition(
        ContentDisposition.ATTACHMENT,
        content_type="image/jpeg",
        config=config,
    )

    assert result is ContentDisposition.ATTACHMENT


def test_ensure_scope_access_user_org_mismatch_raises():
    auth = build_auth_user(organization_id=uuid4())
    scope = build_asset_scope(organization_id=uuid4())

    with pytest.raises(PermissionDeniedError, match="Organization access denied"):
        ensure_scope_access(auth, scope)


def test_ensure_scope_access_user_org_match_passes():
    org_id = STUB_ORGANIZATION_ID
    auth = build_auth_user(organization_id=org_id)
    scope = build_asset_scope(organization_id=org_id)

    ensure_scope_access(auth, scope)


def test_ensure_scope_access_service_auth_skips_check():
    auth = build_service_auth()
    scope = build_asset_scope(organization_id=uuid4())

    ensure_scope_access(auth, scope)
