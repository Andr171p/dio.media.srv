import hashlib
from uuid import UUID

import orjson

from src.domain.processing.types import JsonObject


def build_fingerprint(
    *,
    asset_id: UUID,
    operation: str,
    spec: JsonObject,
    schema_version: int,
    processor_version: str,
    result_version: int,
    execution: JsonObject | None = None,
) -> str:
    payload = {
        "asset_id": str(asset_id),
        "operation": operation,
        "schema_version": schema_version,
        "result_version": result_version,
        "processor_version": processor_version,
        "spec": spec,
        "execution": execution,
    }
    encoded = orjson.dumps(payload, option=orjson.OPT_SORT_KEYS)
    return hashlib.sha256(encoded).hexdigest()


__all__ = ["build_fingerprint"]
