"""Подготовка OPEN multipart upload и пула Asset для k6 smoke."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.load.harness.config import FIXTURES_PATH, SmokeConfig, load_smoke_config


def _headers(config: SmokeConfig) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {config.token}",
        "Content-Type": "application/json",
        "X-Media-Namespace": config.namespace,
    }


async def wait_for_api(config: SmokeConfig, *, timeout_s: float = 60.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    async with httpx.AsyncClient(base_url=config.base_url, timeout=5.0) as client:
        while True:
            try:
                response = await client.get("/openapi.json")
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError(f"API is not ready at {config.base_url}")
            await asyncio.sleep(1.0)


async def prepare_fixtures(config: SmokeConfig, *, output: Path = FIXTURES_PATH) -> dict[str, object]:
    await wait_for_api(config)

    multipart_size = config.multipart_part_count * config.multipart_part_size_bytes
    multipart_upload_id = str(uuid4())
    asset_ids: list[str] = []

    async with httpx.AsyncClient(base_url=config.base_url, timeout=120.0) as client:
        multipart = await client.put(
            f"/api/user/v1/uploads/{multipart_upload_id}",
            headers=_headers(config),
            json={
                "filename": "load-multipart.bin",
                "sizeBytes": multipart_size,
                "contentType": "application/octet-stream",
            },
        )
        multipart.raise_for_status()
        multipart_body = multipart.json()
        if multipart_body["upload"]["mode"] != "multipart":
            raise RuntimeError(
                "Expected multipart mode. Check UPLOAD_MULTIPART_THRESHOLD_BYTES / part size.",
            )
        if multipart_body["upload"]["status"] != "open":
            raise RuntimeError(f"Multipart upload is not OPEN: {multipart_body['upload']['status']}")

        for index in range(config.asset_pool_size):
            upload_id = str(uuid4())
            response = await client.put(
                f"/api/user/v1/uploads/{upload_id}",
                headers=_headers(config),
                json={
                    "filename": f"load-asset-{index}.bin",
                    "sizeBytes": 1024,
                    "contentType": "application/octet-stream",
                },
            )
            response.raise_for_status()
            asset_ids.append(response.json()["upload"]["assetId"])

    payload = {
        "baseUrl": config.base_url,
        "token": config.token,
        "namespace": config.namespace,
        "uploadId": multipart_upload_id,
        "assetIds": asset_ids,
        "signBatchSize": min(config.sign_batch_size, config.multipart_part_count),
        "multipartPartCount": config.multipart_part_count,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=FIXTURES_PATH)
    args = parser.parse_args(argv)

    config = load_smoke_config()
    payload = asyncio.run(prepare_fixtures(config, output=args.output))
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
