import asyncio
import logging

from src.infra.outbox.relay import run_outbox_relay

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_outbox_relay())
