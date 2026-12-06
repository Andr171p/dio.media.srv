from src.domain.assets import Asset, AssetStatus

from .config import ProcessingConfig
from .exceptions import (
    ProcessingDisabledError,
    ProcessingOperationDisabledError,
    ProcessingSourceTooLargeError,
    ProcessingSourceUnavailableError,
)


def validate_processing(asset: Asset, operation: str, config: ProcessingConfig) -> None:
    if not config.enabled:
        raise ProcessingDisabledError()

    if operation not in config.enabled_operations:
        raise ProcessingOperationDisabledError(operation)

    if asset.status != AssetStatus.READY or asset.meta is None:
        raise ProcessingSourceUnavailableError(asset.id)

    limit = config.max_source_size_bytes

    if limit is not None and asset.meta.size_bytes > limit:
        raise ProcessingSourceTooLargeError(size_bytes=asset.meta.size_bytes, max_size_bytes=limit)


__all__ = ["validate_processing"]
