import asyncio

from temporalio.client import Client, ScheduleAlreadyRunningError

from src.infra.temporal.client import connect
from src.infra.temporal.config import TemporalConfig
from src.infra.temporal.schedules import create_expiration_schedule


async def ensure_schedules(client: Client) -> None:
    """Создаёт Temporal schedules Media Core, если их ещё нет."""

    try:
        await create_expiration_schedule(client)
    except ScheduleAlreadyRunningError:
        return


async def main() -> None:
    client = await connect(TemporalConfig())
    await ensure_schedules(client)


if __name__ == "__main__":
    asyncio.run(main())


__all__ = ["ensure_schedules", "main"]
