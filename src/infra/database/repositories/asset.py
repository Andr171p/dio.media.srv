from typing import Any, override

from datetime import UTC, datetime

from ddf.infra.database.sqlalchemy import DataMapper, SqlAlchemyRepository, update_versioned
from sqlalchemy import ColumnElement

from src.domain.assets.models import Asset
from src.domain.assets.security import SecurityReport, SecurityVerdict
from src.domain.assets.types import AssetFailureReason, AssetOrigin, AssetStatus
from src.domain.assets.vo import AssetScope, BlobRef, ChecksumAlgorithm, FileMeta
from src.infra.database.models import AssetOrm


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def security_report_to_json(report: SecurityReport | None) -> dict[str, Any] | None:
    if report is None:
        return None

    return {
        "blob": {
            "storage_id": report.blob.storage_id,
            "key": report.blob.key,
            "version_id": report.blob.version_id,
        },
        "verdict": report.verdict.value,
        "scanner": report.scanner,
        "scanner_version": report.scanner_version,
        "policy_version": report.policy_version,
        "scanned_at": report.scanned_at.isoformat(),
        "signature_database_at": (
            None if report.signature_database_at is None else report.signature_database_at.isoformat()
        ),
        "scanned_bytes": report.scanned_bytes,
        "signature": report.signature,
        "sha256": report.sha256,
    }


def security_report_from_json(payload: dict[str, Any] | None) -> SecurityReport | None:
    if payload is None:
        return None

    blob_payload = payload["blob"]
    signature_database_at = payload.get("signature_database_at")

    return SecurityReport(
        blob=BlobRef(
            storage_id=blob_payload["storage_id"],
            key=blob_payload["key"],
            version_id=blob_payload.get("version_id"),
        ),
        verdict=SecurityVerdict(payload["verdict"]),
        scanner=payload["scanner"],
        scanner_version=payload["scanner_version"],
        policy_version=payload["policy_version"],
        scanned_at=_parse_datetime(payload["scanned_at"]),
        signature_database_at=(None if signature_database_at is None else _parse_datetime(signature_database_at)),
        scanned_bytes=int(payload.get("scanned_bytes", 0)),
        signature=payload.get("signature"),
        sha256=payload.get("sha256"),
    )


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
            origin=entity.origin.value,
            created_by=entity.created_by,
            generated_by_job_id=entity.generated_by_job_id,
            meta_filename=None if meta is None else meta.filename,
            meta_content_type=None if meta is None else meta.content_type,
            meta_size_bytes=None if meta is None else meta.size_bytes,
            meta_checksum_algorithm=None if meta is None or meta.checksum is None else meta.checksum.value,
            blob_storage_id=None if blob is None else blob.storage_id,
            blob_key=None if blob is None else blob.key,
            blob_version_id=None if blob is None else blob.version_id,
            security_report=security_report_to_json(entity.security_report),
            failure_reason=None if entity.failure_reason is None else entity.failure_reason.value,
            ready_at=entity.ready_at,
            deletion_requested_at=entity.deletion_requested_at,
        )

    def from_model(self, model: AssetOrm) -> Asset:
        meta: FileMeta | None = None
        if model.meta_filename is not None:
            checksum = (
                ChecksumAlgorithm(model.meta_checksum_algorithm) if model.meta_checksum_algorithm is not None else None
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
            origin=AssetOrigin(model.origin),
            created_by=model.created_by,
            generated_by_job_id=model.generated_by_job_id,
            meta=meta,
            blob=blob,
            ready_at=model.ready_at,
            deletion_requested_at=model.deletion_requested_at,
            security_report=security_report_from_json(model.security_report),
            failure_reason=(None if model.failure_reason is None else AssetFailureReason(model.failure_reason)),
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
