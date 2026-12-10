"""Guarantees upload/asset binding consistency checks."""

from __future__ import annotations

from uuid import uuid4

import pytest

from src.domain.uploads.exceptions import UploadConflictError, UploadNotFoundError
from src.domain.uploads.logic import ensure_same_upload
from tests.support.factories.assets import build_asset, build_asset_scope, build_file_meta
from tests.support.factories.uploads import build_open_single_session, build_upload_spec


def test_ensure_same_upload_success():
    scope = build_asset_scope()
    actor_id = uuid4()
    spec = build_upload_spec()
    asset = build_asset(scope=scope, created_by=actor_id)
    upload = build_open_single_session(scope=scope, spec=spec)
    upload.asset_id = asset.id

    ensure_same_upload(upload=upload, asset=asset, scope=scope, actor_id=actor_id, spec=spec)


def test_ensure_same_upload_asset_missing_raises():
    scope = build_asset_scope()
    upload = build_open_single_session(scope=scope)

    with pytest.raises(UploadNotFoundError):
        ensure_same_upload(
            upload=upload,
            asset=None,
            scope=scope,
            actor_id=uuid4(),
            spec=upload.spec,
        )


def test_ensure_same_upload_scope_mismatch_raises():
    scope = build_asset_scope()
    other_scope = build_asset_scope()
    actor_id = uuid4()
    asset = build_asset(scope=scope, created_by=actor_id)
    upload = build_open_single_session(scope=other_scope)

    with pytest.raises(UploadNotFoundError):
        ensure_same_upload(upload=upload, asset=asset, scope=scope, actor_id=actor_id, spec=upload.spec)


def test_ensure_same_upload_actor_mismatch_raises():
    scope = build_asset_scope()
    actor_id = uuid4()
    asset = build_asset(scope=scope, created_by=actor_id)
    upload = build_open_single_session(scope=scope)

    with pytest.raises(UploadNotFoundError):
        ensure_same_upload(
            upload=upload,
            asset=asset,
            scope=scope,
            actor_id=uuid4(),
            spec=upload.spec,
        )


def test_ensure_same_upload_spec_conflict_raises():
    scope = build_asset_scope()
    actor_id = uuid4()
    spec = build_upload_spec(filename="a.bin")
    other_spec = build_upload_spec(filename="b.bin")
    asset = build_asset(scope=scope, created_by=actor_id, meta=build_file_meta())
    upload = build_open_single_session(scope=scope, spec=spec)
    upload.asset_id = asset.id

    with pytest.raises(UploadConflictError):
        ensure_same_upload(upload=upload, asset=asset, scope=scope, actor_id=actor_id, spec=other_spec)
