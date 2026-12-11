"""Guarantees completion invariants: artifacts, validation, and atomic transitions."""

from __future__ import annotations

import pytest

from src.domain.processing import ProcessingStatus
from src.domain.processing.exceptions import InvalidProcessingStateError
from tests.support.factories.processing import NOW, make_asset_ref, make_processing_job


@pytest.mark.unit
def test_complete_persists_result_and_artifacts() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    artifact = make_asset_ref()
    result = {"segments": 3}

    job.complete(result=result, artifacts=(artifact,), now=NOW)

    assert job.result == result
    assert job.artifacts == (artifact,)


@pytest.mark.unit
def test_complete_rejects_duplicate_artifact_ids() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    shared_id = make_asset_ref().id
    artifacts = (make_asset_ref(asset_id=shared_id), make_asset_ref(asset_id=shared_id))

    with pytest.raises(ValueError, match="Duplicate output assets"):
        job.complete(result={"ok": True}, artifacts=artifacts, now=NOW)


@pytest.mark.unit
def test_complete_rejects_source_asset_as_output() -> None:
    job = make_processing_job(status=ProcessingStatus.RUNNING)
    source_ref = make_asset_ref(asset_id=job.asset_id)

    with pytest.raises(ValueError, match="Source asset cannot"):
        job.complete(result={"ok": True}, artifacts=(source_ref,), now=NOW)


@pytest.mark.unit
def test_complete_from_cancelling_does_not_partially_mutate() -> None:
    job = make_processing_job(status=ProcessingStatus.CANCELLING)
    before_status = job.status
    before_result = job.result
    before_artifacts = job.artifacts

    with pytest.raises(InvalidProcessingStateError):
        job.complete(result={"orphan": True}, artifacts=(make_asset_ref(),), now=NOW)

    assert job.status is before_status
    assert job.result is before_result
    assert job.artifacts == before_artifacts
