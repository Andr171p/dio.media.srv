"""Сравнение стратегий signing multipart parts.

Запуск:
    uv run python tests/load/bench/sign_strategies.py

Переменные окружения (опционально):
    S3_ENDPOINT_URL, S3_ACCESS_KEY, S3_SECRET_KEY, S3_BUCKET
Если endpoint не задан — поднимается RustFS через testcontainers.
"""

from __future__ import annotations

import asyncio
import os
import statistics
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from ddf.infra.s3 import S3Client, S3Config

BATCH_SIZES = (1, 5, 10, 25, 50, 100)
CONCURRENCY_LIMITS = (1, 4, 8, 16)
REPEAT = 7
WARMUP = 2
PROVIDER_UPLOAD_ID = "bench-upload-id"
STORAGE_KEY = "bench/sign-parts.bin"


SignFn = Callable[[S3Client, Sequence[int]], Awaitable[list[str]]]


async def sign_sequential(client: S3Client, part_numbers: Sequence[int]) -> list[str]:
    return [
        await client.create_upload_part_url(
            storage_key=STORAGE_KEY,
            upload_id=PROVIDER_UPLOAD_ID,
            part_number=number,
            expires_in=600,
        )
        for number in part_numbers
    ]


async def sign_gather(client: S3Client, part_numbers: Sequence[int]) -> list[str]:
    return list(
        await asyncio.gather(
            *(
                client.create_upload_part_url(
                    storage_key=STORAGE_KEY,
                    upload_id=PROVIDER_UPLOAD_ID,
                    part_number=number,
                    expires_in=600,
                )
                for number in part_numbers
            )
        )
    )


def make_bounded(limit: int) -> SignFn:
    async def sign_bounded(client: S3Client, part_numbers: Sequence[int]) -> list[str]:
        semaphore = asyncio.Semaphore(limit)

        async def one(number: int) -> str:
            async with semaphore:
                return await client.create_upload_part_url(
                    storage_key=STORAGE_KEY,
                    upload_id=PROVIDER_UPLOAD_ID,
                    part_number=number,
                    expires_in=600,
                )

        return list(await asyncio.gather(*(one(number) for number in part_numbers)))

    return sign_bounded


@dataclass(frozen=True, slots=True)
class Sample:
    strategy: str
    batch_size: int
    elapsed_ms: float


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((p / 100) * (len(ordered) - 1))))
    return ordered[index]


async def measure(client: S3Client, strategy: str, fn: SignFn, batch_size: int) -> list[Sample]:
    part_numbers = tuple(range(1, batch_size + 1))

    for _ in range(WARMUP):
        await fn(client, part_numbers)

    samples: list[Sample] = []
    for _ in range(REPEAT):
        started = time.perf_counter()
        urls = await fn(client, part_numbers)
        elapsed_ms = (time.perf_counter() - started) * 1000
        if len(urls) != batch_size:
            raise RuntimeError(f"{strategy}: expected {batch_size} urls, got {len(urls)}")
        samples.append(Sample(strategy=strategy, batch_size=batch_size, elapsed_ms=elapsed_ms))
    return samples


def summarize(samples: Sequence[Sample]) -> str:
    values = [sample.elapsed_ms for sample in samples]
    return (
        f"p50={statistics.median(values):7.2f}ms  "
        f"p95={percentile(values, 95):7.2f}ms  "
        f"mean={statistics.fmean(values):7.2f}ms  "
        f"min={min(values):7.2f}ms  "
        f"max={max(values):7.2f}ms"
    )


def build_client_from_env() -> S3Client | None:
    endpoint = os.getenv("S3_ENDPOINT_URL")
    access_key = os.getenv("S3_ACCESS_KEY")
    secret_key = os.getenv("S3_SECRET_KEY")
    bucket = os.getenv("S3_BUCKET", "media-originals")
    if not endpoint or not access_key or not secret_key:
        return None
    return S3Client(
        S3Config(
            access_key=access_key,
            secret_key=secret_key,
            endpoint_url=endpoint,
            bucket=bucket,
            region=os.getenv("S3_REGION", "us-east-1"),
            addressing_style="path",
        )
    )


async def run_with_client(client: S3Client) -> list[Sample]:
    strategies: list[tuple[str, SignFn]] = [
        ("sequential", sign_sequential),
        ("gather", sign_gather),
        *((f"bounded-{limit}", make_bounded(limit)) for limit in CONCURRENCY_LIMITS),
    ]

    # Cold client once, then warm measurements.
    await client.create_upload_part_url(
        storage_key=STORAGE_KEY,
        upload_id=PROVIDER_UPLOAD_ID,
        part_number=1,
        expires_in=600,
    )

    all_samples: list[Sample] = []
    print(f"{'strategy':<14} {'batch':>5}  timing")
    print("-" * 88)

    for batch_size in BATCH_SIZES:
        for strategy, fn in strategies:
            samples = await measure(client, strategy, fn, batch_size)
            all_samples.extend(samples)
            print(f"{strategy:<14} {batch_size:>5}  {summarize(samples)}")
        print("-" * 88)

    return all_samples


def print_verdict(samples: Sequence[Sample]) -> None:
    print()
    print("Verdict vs sequential (p95, batch=50):")
    target = [sample for sample in samples if sample.batch_size == 50]
    by_strategy: dict[str, list[float]] = {}
    for sample in target:
        by_strategy.setdefault(sample.strategy, []).append(sample.elapsed_ms)

    baseline = percentile(by_strategy["sequential"], 95)
    for strategy, values in by_strategy.items():
        p95 = percentile(values, 95)
        delta = ((p95 - baseline) / baseline) * 100 if baseline else 0.0
        print(f"  {strategy:<14} p95={p95:7.2f}ms  ({delta:+.1f}% vs sequential)")

    best_name, best_values = min(by_strategy.items(), key=lambda item: percentile(item[1], 95))
    best_p95 = percentile(best_values, 95)
    improvement = ((baseline - best_p95) / baseline) * 100 if baseline else 0.0
    print()
    if best_name == "sequential" or improvement < 15:
        print(
            f"Recommendation: keep sequential "
            f"(best={best_name}, improvement={improvement:.1f}% < 15% decision threshold)."
        )
    else:
        print(f"Recommendation: consider {best_name} (p95 improvement={improvement:.1f}% over sequential).")


async def _main() -> None:
    client = build_client_from_env()
    if client is not None:
        print(f"Using S3 from env: {os.environ['S3_ENDPOINT_URL']}")
        try:
            samples = await run_with_client(client)
        finally:
            await client.close()
        print_verdict(samples)
        return

    from tests.fixtures.storage import TEST_ACCESS_KEY, TEST_BUCKET, TEST_SECRET_KEY, MediaRustfsContainer

    print("S3 env not set — starting RustFS testcontainer")
    with MediaRustfsContainer() as rustfs:
        client_admin = rustfs.get_client()
        buckets = {bucket["Name"] for bucket in client_admin.list_buckets().get("Buckets", [])}
        if TEST_BUCKET not in buckets:
            client_admin.create_bucket(Bucket=TEST_BUCKET)
        endpoint = rustfs.get_config()["endpoint"]
        client = S3Client(
            S3Config(
                access_key=TEST_ACCESS_KEY,
                secret_key=TEST_SECRET_KEY,
                endpoint_url=f"http://{endpoint}",
                bucket=TEST_BUCKET,
                region="us-east-1",
                addressing_style="path",
            )
        )
        try:
            samples = await run_with_client(client)
        finally:
            await client.close()
        print_verdict(samples)


if __name__ == "__main__":
    asyncio.run(_main())
