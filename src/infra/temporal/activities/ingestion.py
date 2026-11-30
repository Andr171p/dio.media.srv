from datetime import UTC, datetime

from ddf.application.outbox import save_events_to_outbox
from ddf.application.utils import get_or_raise_not_found
from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.application.ingestion import FinalizedUpload, ScanTarget, commands, finalize_upload
from src.application.ingestion.exceptions import UploadSizeMismatchError
from src.application.security import detect_content_type
from src.domain.assets import Asset, AssetStatus, FileMeta
from src.domain.uploads import UploadSession, UploadStatus
from src.infra.temporal.contracts import (
    AcceptanceResult,
    FinalizationResult,
    IngestionFailure,
    IngestionInput,
)
from src.infra.temporal.dependencies import get_worker_deps, multipart_storage, session_factory, storage
from src.infra.temporal.names import ActivityName

from .utils import heartbeat_every


@activity.defn(name=ActivityName.FINALIZE_UPLOAD)
async def finalize(request: IngestionInput) -> FinalizationResult:
    deps = get_worker_deps()

    async with session_factory() as uow:
        upload = await get_or_raise_not_found(
            deps.upload_repository(uow).read,
            request.upload_id,
            UploadSession,
        )
        asset = await get_or_raise_not_found(deps.asset_repository(uow).read, upload.asset_id, Asset)

        if asset.scope != upload.scope:
            raise ApplicationError(
                "Upload and asset scopes do not match.",
                type="IngestionInvariantViolation",
                non_retryable=True,
            )

        if upload.status is UploadStatus.COMPLETED:
            if asset.status is not AssetStatus.QUARANTINED:
                return FinalizationResult()

            if asset.blob is None or asset.meta is None:
                raise ApplicationError(
                    "Accepted asset has no content.",
                    type="IngestionInvariantViolation",
                    non_retryable=True,
                )

            return FinalizationResult(
                upload=FinalizedUpload(
                    upload_id=upload.id,
                    blob=asset.blob,
                    size_bytes=asset.meta.size_bytes,
                ),
            )

        if upload.status is not UploadStatus.FINALIZING:
            return FinalizationResult()

        # Внешние вызовы выполняются после завершения
        # read-only transaction context.

        try:
            async with heartbeat_every():
                result = await finalize_upload(upload, storage=storage, multipart_storage=multipart_storage)
        except UploadSizeMismatchError as exc:
            raise ApplicationError(
                "Uploaded file size does not match.",
                type="UploadSizeMismatch",
                non_retryable=True,
            ) from exc

        return FinalizationResult(upload=result)


@activity.defn(name=ActivityName.ACCEPT_UPLOAD)
async def accept(request: FinalizedUpload) -> AcceptanceResult:
    deps = get_worker_deps()

    async with session_factory() as uow:
        upload = await get_or_raise_not_found(
            deps.upload_repository(uow).read,
            request.upload_id,
            UploadSession,
        )
        asset = await get_or_raise_not_found(deps.asset_repository(uow).read, upload.asset_id, Asset)

        filename = upload.spec.filename

        if upload.status is UploadStatus.COMPLETED:
            if asset.status is not AssetStatus.QUARANTINED:
                return AcceptanceResult()

            if asset.blob != request.blob or asset.meta is None:
                raise ApplicationError(
                    "Accepted upload content mismatch.",
                    type="IngestionInvariantViolation",
                    non_retryable=True,
                )

            return AcceptanceResult(
                target=ScanTarget(
                    asset_id=asset.id,
                    blob=request.blob,
                    size_bytes=asset.meta.size_bytes,
                ),
            )

        content_type = await detect_content_type(request.blob, storage=storage)
        meta = FileMeta(filename=filename, size_bytes=request.size_bytes, content_type=content_type)

        target = await commands.accept_upload(
            request.upload_id,
            request.blob,
            meta,
            upload_repository=deps.upload_repository(uow),
            asset_repository=deps.asset_repository(uow),
            outbox=deps.outbox(uow),
            uow=uow,
        )

        return AcceptanceResult(target=target)


@activity.defn(name=ActivityName.RECORD_INGESTION_FAILURE)
async def record_failure(failure: IngestionFailure) -> None:
    deps = get_worker_deps()

    async with session_factory() as uow:
        upload = await get_or_raise_not_found(
            deps.upload_repository(uow).read,
            failure.upload_id,
            UploadSession,
        )
        asset = await get_or_raise_not_found(deps.asset_repository(uow).read, upload.asset_id, Asset)

        now = datetime.now(UTC)
        aggregates: list[UploadSession | Asset] = []

        if upload.status in {UploadStatus.INITIALIZING, UploadStatus.FINALIZING}:
            upload.fail()
            await deps.upload_repository(uow).update(upload)
            aggregates.append(upload)

        if asset.status in {AssetStatus.PENDING, AssetStatus.QUARANTINED} and asset.request_deletion(now=now):
            await deps.asset_repository(uow).update(asset)
            aggregates.append(asset)

        if not aggregates:
            return

        await save_events_to_outbox(deps.outbox(uow), *aggregates)
        await uow.commit()
