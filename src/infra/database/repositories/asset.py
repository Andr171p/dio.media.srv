from typing import override

from ddf.infra.database.sqlalchemy import DataMapper, SqlAlchemyRepository, update_versioned
from sqlalchemy import ColumnElement

from src.domain.assets.models import Asset
from src.domain.assets.types import AssetStatus
from src.domain.assets.vo import AssetScope, BlobRef, ChecksumAlgorithm, FileMeta
from src.infra.database.models import AssetOrm


class AssetMapper(DataMapper[Asset, AssetOrm]):
    def to_model(self, entity: Asset) -> AssetOrm:
        meta = entity.meta
        blob = entity.blob

        return AssetOrm(
            id=entity.id,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
            deleted_at=entity.deleted_at,
            version=entity.version,
            organization_id=entity.scope.organization_id,
            namespace=entity.scope.namespace,
            status=entity.status.value,
            created_by=entity.created_by,
            meta_filename=None if meta is None else meta.filename,
            meta_content_type=None if meta is None else meta.content_type,
            meta_size_bytes=None if meta is None else meta.size_bytes,
            meta_checksum_algorithm=None if meta is None or meta.checksum is None else meta.checksum.value,
            blob_storage_id=None if blob is None else blob.storage_id,
            blob_key=None if blob is None else blob.key,
            blob_version_id=None if blob is None else blob.version_id,
            ready_at=entity.ready_at,
            deletion_requested_at=entity.deletion_requested_at,
        )

    def from_model(self, model: AssetOrm) -> Asset:
        meta: FileMeta | None = None
        if model.meta_filename is not None:
            checksum = (
                ChecksumAlgorithm(model.meta_checksum_algorithm)
                if model.meta_checksum_algorithm is not None
                else None
            )
            meta = FileMeta(
                filename=model.meta_filename,
                content_type=model.meta_content_type or "",
                size_bytes=model.meta_size_bytes or 0,
                checksum=checksum,
            )

        blob: BlobRef | None = None
        if model.blob_storage_id is not None and model.blob_key is not None:
            blob = BlobRef(
                storage_id=model.blob_storage_id,
                key=model.blob_key,
                version_id=model.blob_version_id,
            )

        return Asset(
            id=model.id,
            created_at=model.created_at,
            updated_at=model.updated_at,
            deleted_at=model.deleted_at,
            version=model.version,
            scope=AssetScope(organization_id=model.organization_id, namespace=model.namespace),
            status=AssetStatus(model.status),
            created_by=model.created_by,
            meta=meta,
            blob=blob,
            ready_at=model.ready_at,
            deletion_requested_at=model.deletion_requested_at,
        )


class SqlAlchemyAssetRepository(SqlAlchemyRepository[Asset, AssetOrm]):
    model = AssetOrm
    data_mapper = AssetMapper()
    filter_whitelist = (
        "status",
        "organizationId",
        "namespace",
        "createdBy",
        "createdAt",
        "readyAt",
        "deletedAt",
    )

    @staticmethod
    def search(query: str) -> ColumnElement[bool]:
        return AssetOrm.meta_filename.ilike(f"{query}%")

    @override
    async def update(self, asset: Asset) -> None:
        await update_versioned(self._session, asset, data_mapper=self.data_mapper, model_cls=self.model)
