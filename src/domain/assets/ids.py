from uuid import UUID, uuid5


def generated_asset_id(job_id: UUID, artifact_type: str) -> UUID:
    """Детерминированный идентификатор сгенерированного ``Asset``."""
    return uuid5(job_id, artifact_type)
