from functools import partial
from uuid import UUID

from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.processing.workspace import purge_processing_workspace
from src.application.vision import commands, publication
from src.application.vision.dtos import VisionExecution
from src.application.vision.operations import VISION_OPERATION
from src.domain.assets import PRIMARY_STORAGE_ID
from src.infra.aitunnel.config import AITUNNEL_PROVIDER
from src.infra.temporal.dependencies.vision import get_vision_deps, inference_scope, publication_scope, session_factory
from src.infra.temporal.errors import handle_provider_errors
from src.infra.temporal.names import ActivityName

from ._helpers import load_call, load_job, load_source_blob
from .utils import heartbeat_every

_load_job = partial(
    load_job,
    get_deps=get_vision_deps,
    session_factory=session_factory,
    expected_operation=VISION_OPERATION,
)


@activity.defn(name=ActivityName.ANALYZE_IMAGE)
async def analyze_image(job_id: UUID) -> UUID:
    deps = get_vision_deps()

    async with heartbeat_every():
        job = await _load_job(job_id)
        provider = VisionExecution.model_validate(job.execution).model.provider
        if provider != AITUNNEL_PROVIDER:
            raise ApplicationError(
                f"Vision provider unavailable: {provider}",
                type="VisionProviderUnavailable",
                non_retryable=True,
            )

        blob = await load_source_blob(job, get_deps=get_vision_deps, session_factory=session_factory)

        with handle_provider_errors():
            result = await commands.analyze_image(
                job,
                source_key=blob.key,
                source_version_id=blob.version_id,
                analyzer=deps.analyzer,
                preparer=deps.image_preparer,
                storage=deps.storage,
                scope=inference_scope,
                max_source_bytes=deps.max_source_bytes,
            )

        return result.call_id


@activity.defn(name=ActivityName.FINALIZE_VISION)
async def finalize_vision(job_id: UUID, call_id: UUID) -> None:
    async with heartbeat_every():
        job = await _load_job(job_id)
        call = await load_call(call_id, session_factory=session_factory)
        await publication.finalize_vision_result(job, call, storage=get_vision_deps().storage)


@activity.defn(name=ActivityName.STAGE_VISION)
async def stage_vision(job_id: UUID) -> UUID:
    async with heartbeat_every():
        job = await _load_job(job_id)
        return await publication.stage_vision(
            job,
            storage=get_vision_deps().storage,
            storage_id=PRIMARY_STORAGE_ID,
            scope=publication_scope,
        )


@activity.defn(name=ActivityName.PUBLISH_VISION)
async def publish_vision(job_id: UUID, asset_id: UUID) -> None:
    async with heartbeat_every():
        job = await _load_job(job_id)
        await publication.publish_vision(job, asset_id, storage=get_vision_deps().storage, scope=publication_scope)


@activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
async def purge_processing_workspace_activity(job_id: UUID) -> None:
    storage = get_vision_deps().storage

    async with heartbeat_every():
        await purge_processing_workspace(job_id, storage=storage, multipart_storage=storage)
