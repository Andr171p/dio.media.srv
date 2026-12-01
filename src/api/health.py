from ddf.api.health import HealthCheck, HealthState, create_health_router
from sqlalchemy import text

from src.api.dependencies import db, storage


async def check_database() -> None:
    async with db.engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def check_storage() -> None:
    async with storage.s3_client.get_client() as client:
        await client.head_bucket(Bucket=storage.s3_config.bucket)


health_state = HealthState()
health_checks = (HealthCheck("postgres", check_database), HealthCheck("s3", check_storage))

router = create_health_router(health_checks, health_state)

__all__ = ["health_state", "router"]
