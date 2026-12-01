import asyncio

from src.bootstrap.observability import process_observability
from src.infra.outbox.relay import run_outbox_relay

if __name__ == "__main__":
    with process_observability():
        asyncio.run(run_outbox_relay())
