"""Outbox relay entry for managed E2E (libmagic stub before importing app packages)."""

from __future__ import annotations

import asyncio

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.magic_stub import ensure_libmagic

apply_e2e_env()
ensure_libmagic()

from src.infra.outbox.relay import run_outbox_relay  # noqa: E402


def main() -> None:
    asyncio.run(run_outbox_relay())


if __name__ == "__main__":
    main()
