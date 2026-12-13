from typing import TYPE_CHECKING, Protocol

from collections.abc import Callable
from uuid import UUID

from ddf.application.utils import get_or_raise_not_found
from temporalio.exceptions import ApplicationError

from src.application.inference import InferenceCall
from src.application.processing.exceptions import ProcessingSourceUnavailableError
from src.domain.assets import PRIMARY_STORAGE_ID, Asset, BlobRef
from src.domain.processing import ProcessingJob
from src.infra.temporal.dependencies.inference import inference_repository
from src.infra.temporal.dependencies.session import SessionFactory

if TYPE_CHECKING:
    from src.infra.temporal.dependencies.processing import ProcessingDeps


class _HasProcessingDeps(Protocol):
    @property
    def processing(self) -> "ProcessingDeps": ...


type DepsGetter = Callable[[], _HasProcessingDeps]


async def load_job(
    job_id: UUID,
    *,
    get_deps: DepsGetter,
    session_factory: SessionFactory,
    expected_operation: str | None = None,
) -> ProcessingJob:
    deps = get_deps()

    async with session_factory() as session:
        job = await get_or_raise_not_found(deps.processing.job_repository(session).read, job_id, ProcessingJob)

    if expected_operation is not None and job.operation != expected_operation:
        raise ApplicationError("Unexpected processing operation", type="InvalidProcessingOperation", non_retryable=True)

    return job


async def load_source_blob(job: ProcessingJob, *, get_deps: DepsGetter, session_factory: SessionFactory) -> BlobRef:
    deps = get_deps()

    async with session_factory() as session:
        asset = await get_or_raise_not_found(deps.processing.asset_repository(session).read, job.asset_id, Asset)

    if not asset.is_ready or asset.scope != job.scope or asset.blob is None:
        raise ProcessingSourceUnavailableError(asset.id)

    if asset.blob.storage_id != PRIMARY_STORAGE_ID:
        raise ApplicationError("Unsupported source storage", type="UnsupportedStorage", non_retryable=True)

    return asset.blob


async def load_call(call_id: UUID, *, session_factory: SessionFactory) -> InferenceCall:
    async with session_factory() as session:
        return await get_or_raise_not_found(inference_repository(session).get, call_id, InferenceCall)


__all__ = ["load_call", "load_job", "load_source_blob"]
