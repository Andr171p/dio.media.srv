import argparse
import asyncio
import sys

from src.bootstrap.observability import process_observability

from .runtime import WORKER_NAMES, run_worker


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run a Temporal worker process.")
    parser.add_argument(
        "name",
        choices=WORKER_NAMES,
        help="Worker process to start. Use media only for local/e2e (core+storage+security).",
    )
    args = parser.parse_args(argv)

    with process_observability():
        asyncio.run(run_worker(args.name))


if __name__ == "__main__":
    main(sys.argv[1:])
