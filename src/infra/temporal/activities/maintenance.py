from temporalio import activity

from src.application.uploads import commands
from src.infra.temporal.dependencies.media import get_media_deps, session_factory
from src.infra.temporal.names import ActivityName


@activity.defn(name=ActivityName.EXPIRE_UPLOADS)
async def expire_uploads(limit: int) -> int:
    deps = get_media_deps()

    async with session_factory() as uow:
        return await commands.expire_uploads_batch(
            limit=limit,
            upload_repository=deps.upload_repository(uow),
            asset_repository=deps.asset_repository(uow),
            outbox=deps.outbox(uow),
            uow=uow,
        )
