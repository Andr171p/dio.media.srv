import time
from uuid import UUID

from temporalio import activity

from src.application.deletion import DeletionPlan, commands, queries
from src.application.processing.workspace import purge_processing_workspace
from src.infra.observability import media_metrics
from src.infra.temporal.dependencies.media import (
    deletion_config,
    get_media_deps,
    multipart_storage,
    session_factory,
    storage,
)
from src.infra.temporal.names import ActivityName

from .utils import heartbeat_every


@activity.defn(name=ActivityName.PREPARE_DELETION)
async def prepare(asset_id: UUID) -> DeletionPlan:
    deps = get_media_deps()

    async with session_factory() as uow:
        return await queries.prepare_deletion(
            asset_id,
            config=deletion_config,
            asset_repository=deps.asset_repository(uow),
            upload_repository=deps.upload_repository(uow),
        )


@activity.defn(name=ActivityName.DELETE_OBJECTS)
async def delete_objects(plan: DeletionPlan) -> None:
    async with heartbeat_every():
        await commands.delete_asset_objects(plan, storage=storage, multipart_storage=multipart_storage)


@activity.defn(name=ActivityName.COMPLETE_DELETION)
async def complete(asset_id: UUID) -> None:
    deps = get_media_deps()

    async with session_factory() as uow:
        await commands.complete_deletion(
            asset_id,
            asset_repository=deps.asset_repository(uow),
            outbox=deps.outbox(uow),
            uow=uow,
        )


@activity.defn(name=ActivityName.PURGE_PROCESSING_WORKSPACE)
async def purge_processing_workspace_activity(job_id: UUID) -> None:
    """Best-effort очистка эфемерного ``processing/{job_id}/`` workspace в S3."""

    async with heartbeat_every():
        started = time.perf_counter()
        try:
            await purge_processing_workspace(job_id, storage=storage, multipart_storage=multipart_storage)
        except Exception:
            media_metrics.workspace_purge(outcome="error", duration_ms=(time.perf_counter() - started) * 1000.0)
            raise

        media_metrics.workspace_purge(outcome="ok", duration_ms=(time.perf_counter() - started) * 1000.0)
