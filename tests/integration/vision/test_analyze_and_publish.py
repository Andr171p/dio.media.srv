"""Vision persists provider evidence and publishes a durable scoped JSON artifact."""

import asyncio
import base64
import hashlib
import logging
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from ddf.application.storage import read_bytes
from sqlalchemy import text

from src.application.inference import InferenceStatus, StoredInferenceResponse, UsageMetric
from src.application.inference.events import InferenceUsageUpdated
from src.application.inference.exceptions import InferenceCallConflictError, InferenceRecoveryRequiredError
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.processing.workspace import purge_processing_workspace
from src.application.vision.dtos import VisionExecution, VisionResult
from src.application.vision.publication import finalize_vision_result, publish_vision, stage_vision
from src.domain.processing import ProcessingStatus
from src.domain.processing.events import ProcessingJobSucceeded
from src.infra.temporal.dependencies.inference import make_inference_scope
from tests.integration.vision.harness import VisionHarness
from tests.support.clients.eventually import eventually
from tests.support.factories.security import build_security_report
from tests.support.provider_simulator.aitunnel import VISION_RESULT, VISION_USAGE
from tests.support.provider_simulator.scenarios import ProviderScenario
from tests.support.vision import build_vision_png

pytestmark = pytest.mark.integration


async def test_analysis_uses_saved_profile_and_persists_checkpoint_and_charge(vision_harness: VisionHarness) -> None:
    job, blob = await vision_harness.create_job()
    execution = VisionExecution.model_validate(job.execution)
    vision_harness.config.balanced = vision_harness.config.accuracy

    result = await vision_harness.analyze(job, blob)

    call = await vision_harness.read_call(job.id)
    request = (await vision_harness.admin.counters())["last_vision_request"]
    assert request["model"] == execution.model.id
    assert request["max_tokens"] == execution.max_output_tokens
    assert request["prompt_sha256"] == hashlib.sha256(execution.prompt.encode()).hexdigest()
    assert call.status is InferenceStatus.SUCCEEDED
    assert call.result_key == result.object_key
    assert call.provider_request_id == "sim-vision-1"
    assert call.usage.metrics[UsageMetric.TOTAL_TOKENS] == VISION_USAGE["total_tokens"]
    assert call.usage.reported_charge.amount == Decimal(VISION_USAGE["cost_rub"])
    data = await read_bytes(vision_harness.storage, result.object_key)
    checkpoint = StoredInferenceResponse[VisionResult].model_validate_json(data)
    assert checkpoint.job_id == job.id
    assert checkpoint.call_id == call.id
    assert checkpoint.result == VisionResult.model_validate(VISION_RESULT)


@pytest.mark.resilience
async def test_checkpoint_recovers_after_db_failure_without_rereading_source(vision_harness: VisionHarness) -> None:
    job, blob = await vision_harness.create_job()

    async def fail_completion(event: InferenceUsageUpdated) -> None:
        if event.status is InferenceStatus.SUCCEEDED:
            raise RuntimeError("completion transaction failed")

    scope = make_inference_scope(vision_harness.database, publish_usage=fail_completion)
    with pytest.raises(RuntimeError, match="completion transaction failed"):
        await vision_harness.analyze(job, blob, scope=scope)
    assert (await vision_harness.read_call(job.id)).status is InferenceStatus.RUNNING
    await vision_harness.storage.delete(storage_key=blob.key, version_id=blob.version_id)

    recovered = await vision_harness.analyze(job, blob)

    assert (await vision_harness.read_call(job.id)).result_key == recovered.object_key
    assert await vision_harness.admin.submission_count() == 1


async def test_publication_is_idempotent_and_artifact_survives_workspace_cleanup(vision_harness: VisionHarness) -> None:
    job, blob = await vision_harness.create_job()
    await vision_harness.analyze(job, blob)
    call = await vision_harness.read_call(job.id)
    storage = vision_harness.storage
    scope = vision_harness.publication
    await finalize_vision_result(job, call, storage=storage)
    asset_id = await stage_vision(job, storage=storage, storage_id="primary", scope=scope)
    async with scope() as tx:
        asset = await tx.asset_repository.read(asset_id)
        assert asset is not None and asset.blob is not None and asset.meta is not None
        now = datetime.now(UTC)
        asset.mark_ready(
            now=now,
            report=build_security_report(
                blob=asset.blob,
                scanned_at=now,
                scanned_bytes=asset.meta.size_bytes,
            ),
        )
        await tx.asset_repository.update(asset)
        await tx.uow.commit()

    await publish_vision(job, asset_id, storage=storage, scope=scope)
    async with scope() as tx:
        finished = await tx.job_repository.read(job.id)
    assert finished is not None
    await purge_processing_workspace(job.id, storage=storage, multipart_storage=storage)
    await publish_vision(finished, asset_id, storage=storage, scope=scope)

    assert finished.status is ProcessingStatus.SUCCEEDED
    assert finished.result == {
        "kind": VISION_RESULT["kind"],
        "description": VISION_RESULT["description"],
    }
    assert finished.artifacts[0].id == asset_id
    assert asset.generated_by_job_id == job.id
    assert asset.scope == job.scope
    content = await read_bytes(storage, asset.blob.key, version_id=asset.blob.version_id)
    assert VisionResult.model_validate_json(content) == VisionResult.model_validate(VISION_RESULT)
    async with vision_harness.database() as session:
        count = await session.scalar(
            text("SELECT count(*) FROM outbox_messages WHERE type_ = :event"),
            {
                "event": ProcessingJobSucceeded.event_type,
            },
        )
    assert count == 1


async def test_checkpoint_from_another_job_is_rejected(vision_harness: VisionHarness) -> None:
    job, blob = await vision_harness.create_job()
    other, _ = await vision_harness.create_job()
    await vision_harness.analyze(job, blob)
    call = await vision_harness.read_call(job.id)

    with pytest.raises(InferenceCallConflictError):
        await finalize_vision_result(other, call, storage=vision_harness.storage)


@pytest.mark.concurrency
async def test_second_executor_cannot_submit_while_vision_call_is_running(vision_harness: VisionHarness) -> None:
    job, blob = await vision_harness.create_job()
    await vision_harness.admin.set_scenario(ProviderScenario.PAUSED)

    async with asyncio.TaskGroup() as tasks:
        first = tasks.create_task(vision_harness.analyze(job, blob))
        try:
            await eventually(
                vision_harness.admin.counters,
                lambda counters: counters["active_requests"] == 1 and counters["last_vision_request"] is not None,
            )
            with pytest.raises(InferenceRecoveryRequiredError):
                await vision_harness.analyze(job, blob)
        finally:
            await vision_harness.admin.set_scenario()

    assert (await vision_harness.read_call(job.id)).id == first.result().call_id
    assert await vision_harness.admin.submission_count() == 1


@pytest.mark.security
async def test_invalid_result_keeps_request_id_without_retry_or_input_in_logs(
    vision_harness: VisionHarness,
    caplog: pytest.LogCaptureFixture,
) -> None:
    job, blob = await vision_harness.create_job()
    prompt = VisionExecution.model_validate(job.execution).prompt
    await vision_harness.admin.set_scenario(ProviderScenario.INVALID_RESPONSE)

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError) as error:
        await vision_harness.analyze(job, blob)
    with pytest.raises(InferenceRecoveryRequiredError):
        await vision_harness.analyze(job, blob)

    assert error.value.error_type is ProviderErrorType.INVALID_RESPONSE
    assert prompt not in str(error.value)
    assert prompt not in caplog.text
    image = base64.b64encode(build_vision_png()).decode()
    assert image not in str(error.value)
    assert image not in caplog.text
    call = await vision_harness.read_call(job.id)
    assert call.provider_request_id == "sim-vision-1"
    assert call.result_key is None
    assert call.status is not InferenceStatus.SUCCEEDED
    assert await vision_harness.admin.submission_count() == 1


class MissingInvalidResponseUsageError(AssertionError):
    """Known failure specific to missing usage on a validated HTTP 200 envelope."""


@pytest.mark.xfail(
    strict=True, raises=MissingInvalidResponseUsageError, reason="ProviderError cannot carry inference usage"
)
@pytest.mark.parametrize(
    ("scenario", "error_code"),
    [
        (ProviderScenario.INVALID_RESPONSE, "invalid_vision_result"),
        (ProviderScenario.TRUNCATED_RESPONSE, "truncated_response"),
    ],
)
async def test_invalid_result_preserves_known_inference_charge(
    vision_harness: VisionHarness,
    scenario: ProviderScenario,
    error_code: str,
) -> None:
    job, blob = await vision_harness.create_job()
    await vision_harness.admin.set_scenario(scenario)

    with pytest.raises(ProviderError) as error:
        await vision_harness.analyze(job, blob)

    assert error.value.error_type is ProviderErrorType.INVALID_RESPONSE
    assert error.value.code == error_code
    call = await vision_harness.read_call(job.id)
    assert call.status is not InferenceStatus.SUCCEEDED
    assert call.provider_request_id == "sim-vision-1"
    if call.usage is None:
        raise MissingInvalidResponseUsageError
    assert call.usage.metrics[UsageMetric.TOTAL_TOKENS] == VISION_USAGE["total_tokens"]
    assert call.usage.reported_charge.amount == Decimal(VISION_USAGE["cost_rub"])
