from datetime import datetime
from uuid import UUID

from ddf.domain.exceptions import InvalidStateError

from .models import Asset
from .types import AssetOrigin, AssetStatus
from .vo import AssetScope


def _validate_origin_provenance(origin: AssetOrigin, generated_by_job_id: UUID | None) -> None:
    """Проверяет согласованность ``origin`` и ``generated_by_job_id``."""

    if origin is AssetOrigin.GENERATED and generated_by_job_id is None:
        raise InvalidStateError("Generated asset requires generated_by_job_id.")

    if origin is AssetOrigin.UPLOADED and generated_by_job_id is not None:
        raise InvalidStateError("Uploaded asset cannot have generated_by_job_id.")


def create_asset(
    *,
    scope: AssetScope,
    origin: AssetOrigin = AssetOrigin.UPLOADED,
    created_by: UUID | None = None,
    generated_by_job_id: UUID | None = None,
    asset_id: UUID | None = None,
    created_at: datetime | None = None,
) -> Asset:
    """Создаёт ``PENDING`` ``Asset`` с проверкой provenance-инвариантов."""

    _validate_origin_provenance(origin, generated_by_job_id)

    asset = Asset(
        scope=scope,
        status=AssetStatus.PENDING,
        origin=origin,
        created_by=created_by,
        generated_by_job_id=generated_by_job_id,
    )

    if asset_id is not None:
        asset.id = asset_id

    if created_at is not None:
        asset.created_at = created_at

    return asset


__all__ = ["create_asset"]
