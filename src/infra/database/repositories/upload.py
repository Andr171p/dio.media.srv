from typing import Any, cast, override

from datetime import datetime
from uuid import UUID

from ddf.infra.database.sqlalchemy import DataMapper, SqlAlchemyRepository, update_versioned
from sqlalchemy import ColumnElement, select

from src.domain.assets.vo import AssetScope, BlobRef, Checksum, ChecksumAlgorithm
from src.domain.uploads.models import UploadSession
from src.domain.uploads.types import CompletionPart, UploadMode, UploadStatus
from src.domain.uploads.vo import UploadSpec, UploadTarget
from src.infra.database.models.uploads import UploadSessionOrm


def _completion_parts_to_json(parts: tuple[CompletionPart, ...] | None) -> list[list[Any]] | None:
    return None if parts is None else [[number, etag] for number, etag in parts]


def _completion_parts_from_json(value: list[Any] | None) -> tuple[CompletionPart, ...] | None:
    if value is None:
        return None
    return tuple(cast(CompletionPart, (int(item[0]), str(item[1]))) for item in value)


class UploadSessionMapper(DataMapper[UploadSession, UploadSessionOrm]):
    def to_model(self, entity: UploadSession) -> UploadSessionOrm:
        checksum = entity.spec.checksum
        target = entity.target
        blob = None if target is None else target.blob

        return UploadSessionOrm(
            id=entity.id,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            deleted_at=entity.deleted_at,
            version=entity.version,
            asset_id=entity.asset_id,
            organization_id=entity.scope.organization_id,
            namespace=entity.scope.namespace,
            spec_filename=entity.spec.filename,
            spec_size_bytes=entity.spec.size_bytes,
            spec_content_type=entity.spec.content_type,
            spec_checksum_algorithm=None if checksum is None else checksum.algorithm.value,
            spec_checksum_value=None if checksum is None else checksum.value,
            mode=entity.mode.value,
            status=entity.status.value,
            expires_at=entity.expires_at,
            part_size_bytes=entity.part_size_bytes,
            completion_parts=_completion_parts_to_json(entity.completion_parts),
            target_storage_id=None if blob is None else blob.storage_id,
            target_key=None if blob is None else blob.key,
            target_version_id=None if blob is None else blob.version_id,
            provider_upload_id=None if target is None else target.provider_upload_id,
            completed_at=entity.completed_at,
        )

    def from_model(self, model: UploadSessionOrm) -> UploadSession:
        checksum: Checksum | None = None
        if model.spec_checksum_algorithm is not None and model.spec_checksum_value is not None:
            checksum = Checksum(
                algorithm=ChecksumAlgorithm(model.spec_checksum_algorithm),
                value=model.spec_checksum_value,
            )

        target: UploadTarget | None = None
        if model.target_storage_id is not None and model.target_key is not None:
            target = UploadTarget(
                blob=BlobRef(
                    storage_id=model.target_storage_id,
                    key=model.target_key,
                    version_id=model.target_version_id,
                ),
                provider_upload_id=model.provider_upload_id,
            )

        return UploadSession(
            id=model.id,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            version=model.version,
            asset_id=model.asset_id,
            scope=AssetScope(organization_id=model.organization_id, namespace=model.namespace),
            spec=UploadSpec(
                filename=model.spec_filename,
                size_bytes=model.spec_size_bytes,
                content_type=model.spec_content_type,
                checksum=checksum,
            ),
            mode=UploadMode(model.mode),
            status=UploadStatus(model.status),
            expires_at=model.expires_at,
            part_size_bytes=model.part_size_bytes,
            completion_parts=_completion_parts_from_json(model.completion_parts),
            target=target,
            completed_at=model.completed_at,
        )


class SqlAlchemyUploadSessionRepository(SqlAlchemyRepository[UploadSession, UploadSessionOrm]):
    model = UploadSessionOrm
    data_mapper = UploadSessionMapper()
    filter_whitelist = (
        "status",
        "mode",
        "organizationId",
        "namespace",
        "assetId",
        "expiresAt",
        "createdAt",
        "completedAt",
        "deletedAt",
    )

    @staticmethod
    def search(query: str) -> ColumnElement[bool]:
        return UploadSessionOrm.spec_filename.ilike(f"{query}%")

    @override
    async def update(self, upload: UploadSession) -> None:
        await update_versioned(self._session, upload, data_mapper=self.data_mapper, model_cls=self.model)

    async def read_by_asset_id(self, asset_id: UUID) -> UploadSession | None:
        stmt = (
            select(self.model)
            .where(self.model.asset_id == asset_id, self.model.deleted_at.is_(None))
            .limit(1)
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return None if model is None else self.data_mapper.from_model(model)

    async def find_expired(self, *, now: datetime, limit: int) -> tuple[UploadSession, ...]:
        if limit <= 0:
            return ()

        stmt = (
            select(self.model)
            .where(
                self.model.deleted_at.is_(None),
                self.model.status.in_((UploadStatus.INITIALIZING.value, UploadStatus.OPEN.value)),
                self.model.expires_at <= now,
            )
            .order_by(self.model.expires_at.asc(), self.model.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        models = result.scalars().all()
        return tuple(self.data_mapper.from_model(model) for model in models)
