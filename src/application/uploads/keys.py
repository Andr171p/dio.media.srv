from uuid import UUID

from src.domain.assets.vo import AssetScope


def build_staging_key(scope: AssetScope, upload_id: UUID) -> str:
    return f"quarantine/{scope.organization_id}/{scope.namespace}/{upload_id}"
