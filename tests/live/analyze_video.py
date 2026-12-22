"""Анализ видеофайла через поднятый Media API: загрузка, ``video_analysis``, JSON с результатом.

Сценарий клиента: загрузка (single PUT или multipart), ожидание проверки asset, создание задачи,
опрос до терминального статуса, скачивание таймлайна и транскрипта. Прогресс OCR / Vision /
транскрипции берётся из ``inference_calls`` (локальная БД из ``.env``), отключается ``--no-db``.

Сначала поднимите Media с реальными провайдерами: ``python -m tests.live.run_stack``. Затем::

    uv run --group test python tests/live/analyze_video.py "C:\\video\\meeting.mp4"
    uv run --group test python tests/live/analyze_video.py meeting.mp4 --profile accurate --out result.json

Платные вызовы: каждый выбранный кадр — OCR и Vision, плюс транскрипция всей аудиодорожки.
"""

from __future__ import annotations

from typing import Any

import argparse
import asyncio
import json
import logging
import mimetypes
import os
import sys
import time
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID, uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

log = logging.getLogger("media.analyze")

API_PREFIX = "/api/user/v1"
DEFAULT_BASE_URL = os.getenv("MEDIA_API_URL", "http://127.0.0.1:18080")
DEFAULT_TOKEN = os.getenv("MEDIA_API_TOKEN", "e2e-managed-token")
DEFAULT_NAMESPACE = os.getenv("MEDIA_API_NAMESPACE", "live")
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
SIGN_BATCH = 100
POLL_INTERVAL_S = 5.0
PROFILES: dict[str, dict[str, Any]] = {
    "fast": {
        "transcription": {"profile": "fast"},
        "ocr": {"mode": "fast"},
        "vision": {"mode": "fast"},
    },
    "accurate": {
        "transcription": {"profile": "accurate"},
        "ocr": {"mode": "accuracy"},
        "vision": {"mode": "accuracy"},
    },
}


class MediaApiError(RuntimeError):
    pass


def _check(response: httpx.Response, *expected: int) -> dict[str, Any]:
    if response.status_code not in expected:
        raise MediaApiError(
            f"{response.request.method} {response.request.url} -> {response.status_code}: {response.text}"
        )
    return response.json() if response.content else {}


def build_params(args: argparse.Namespace) -> dict[str, Any]:
    if args.params:
        return json.loads(Path(args.params).read_text(encoding="utf-8"))

    profile = PROFILES[args.profile]
    params: dict[str, Any] = {
        "mode": args.mode,
        "content_type": args.content_type,
        "failure_policy": "best_effort" if args.best_effort else "strict",
        "transcription": None if args.no_transcription else {**profile["transcription"], "language": args.language},
        "ocr": None if args.no_ocr else {**profile["ocr"], "languages": [args.language]},
        "vision": None if args.no_vision else {**profile["vision"], "language": args.language},
    }
    if args.max_frames is not None:
        params["max_visual_frames"] = args.max_frames
    if args.start is not None or args.end is not None:
        params["time_range"] = {
            "start_ms": int((args.start or 0) * 1000),
            "end_ms": int(args.end * 1000) if args.end is not None else None,
        }
    return params


async def upload(client: httpx.AsyncClient, headers: dict[str, str], path: Path, size: int) -> UUID:
    content_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
    upload_id = uuid4()
    log.info("Загрузка %s (%.1f MiB, %s)", path.name, size / 1024**2, content_type)

    created = _check(
        await client.put(
            f"{API_PREFIX}/uploads/{upload_id}",
            headers=headers,
            json={"filename": path.name, "sizeBytes": size, "contentType": content_type},
        ),
        201,
    )
    grant = created["grant"]

    if grant["type"] == "put":
        content = await asyncio.to_thread(path.read_bytes)
        put = await client.put(grant["url"], content=content, headers=grant["headers"])
        if put.status_code not in {200, 204}:
            raise MediaApiError(f"PUT upload -> {put.status_code}: {put.text}")
        parts: list[dict[str, Any]] = []
    else:
        parts = await _upload_parts(client, headers, upload_id, path, grant["partSizeBytes"], grant["partCount"])

    completed = _check(
        await client.post(f"{API_PREFIX}/uploads/{upload_id}/complete", headers=headers, json={"parts": parts}),
        200,
    )
    asset_id = UUID(str(completed["assetId"]))
    log.info("Загрузка завершена, asset %s", asset_id)
    return asset_id


async def _upload_parts(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    upload_id: UUID,
    path: Path,
    part_size: int,
    part_count: int,
) -> list[dict[str, Any]]:
    log.info("Multipart: %d частей по %.1f MiB", part_count, part_size / 1024**2)
    parts: list[dict[str, Any]] = []
    with path.open("rb") as source:
        for first in range(1, part_count + 1, SIGN_BATCH):
            numbers = list(range(first, min(first + SIGN_BATCH, part_count + 1)))
            grants = _check(
                await client.post(
                    f"{API_PREFIX}/uploads/{upload_id}/parts/sign",
                    headers=headers,
                    json={"partNumbers": numbers},
                ),
                200,
            )
            for grant in grants:
                source.seek((grant["partNumber"] - 1) * part_size)
                put = await client.put(grant["url"], content=source.read(part_size), headers=grant.get("headers") or {})
                if put.status_code not in {200, 204}:
                    raise MediaApiError(f"PUT part {grant['partNumber']} -> {put.status_code}: {put.text}")
                parts.append({"partNumber": grant["partNumber"], "etag": put.headers["etag"].strip('"')})
                log.info("  часть %d/%d загружена", grant["partNumber"], part_count)
    return parts


async def wait_asset_ready(client: httpx.AsyncClient, headers: dict[str, str], asset_id: UUID, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        asset = _check(await client.get(f"{API_PREFIX}/assets/{asset_id}", headers=headers), 200)
        if asset["status"] != status:
            status = asset["status"]
            log.info("Asset: %s", status)
        if status == "ready":
            return
        if status in {"rejected", "deleted", "failed"}:
            raise MediaApiError(f"Asset {asset_id} перешёл в статус {status}: {asset}")
        await asyncio.sleep(2.0)
    raise MediaApiError(f"Asset {asset_id} не стал ready за {timeout:.0f} с (последний статус {status})")


def _capability(step: str) -> str:
    return "transcription" if step.startswith("video:audio:") else step.rsplit(":", 1)[-1]


async def _inference_calls(job_id: UUID) -> list[dict[str, Any]]:
    from tests.e2e.helpers import inference_calls

    return await inference_calls(job_id)


def _progress(calls: list[dict[str, Any]]) -> str:
    by_capability: dict[str, Counter[str]] = defaultdict(Counter)
    for call in calls:
        by_capability[_capability(call["step"])][call["status"]] += 1
    return ", ".join(
        f"{capability} {counts['succeeded']}/{sum(counts.values())}"
        + (f" (failed {counts['failed']})" if counts["failed"] else "")
        for capability, counts in sorted(by_capability.items())
    )


async def wait_job(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    asset_id: UUID,
    job_id: UUID,
    *,
    timeout: float,
    db_progress: bool,
) -> dict[str, Any]:
    url = f"{API_PREFIX}/assets/{asset_id}/processing-jobs/{job_id}"
    started = time.monotonic()
    status = progress = None
    while time.monotonic() - started < timeout:
        job = _check(await client.get(url, headers=headers), 200)
        elapsed = time.monotonic() - started
        if job["status"] != status:
            status = job["status"]
            log.info("[%6.0f с] Задача: %s", elapsed, status)
        if db_progress:
            try:
                current = _progress(await _inference_calls(job_id))
            except Exception as exc:
                log.warning("Прогресс из БД недоступен (%s), отключаю", exc)
                db_progress = False
            else:
                if current and current != progress:
                    progress = current
                    log.info("[%6.0f с] Inference: %s", elapsed, progress)
        if status in TERMINAL_STATUSES:
            return job
        await asyncio.sleep(POLL_INTERVAL_S)
    raise MediaApiError(f"Задача {job_id} не завершилась за {timeout:.0f} с (статус {status})")


async def download(client: httpx.AsyncClient, headers: dict[str, str], asset_id: str) -> bytes:
    grant = _check(await client.post(f"{API_PREFIX}/assets/{asset_id}/download", headers=headers, json={}), 200)
    response = await client.get(grant["url"])
    if response.status_code != 200:
        raise MediaApiError(f"Скачивание {asset_id} -> {response.status_code}")
    return response.content


def _number(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def summarize_calls(calls: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, dict[str, Any]] = {}
    for call in calls:
        item = summary.setdefault(
            _capability(call["step"]),
            {"calls": 0, "statuses": Counter(), "models": set(), "usage": defaultdict(Decimal)},
        )
        item["calls"] += 1
        item["statuses"][call["status"]] += 1
        item["models"].add(f"{call['provider']}/{call['model']}")
        for metric, value in ((call.get("usage") or {}).get("metrics") or {}).items():
            if (number := _number(value)) is not None:
                item["usage"][metric] += number
    return {
        capability: {
            "calls": item["calls"],
            "statuses": dict(item["statuses"]),
            "models": sorted(item["models"]),
            "usage": {metric: str(total) for metric, total in item["usage"].items()},
        }
        for capability, item in sorted(summary.items())
    }


async def analyze(args: argparse.Namespace, path: Path, size: int) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {args.token}", "X-Media-Namespace": args.namespace}
    params = build_params(args)
    log.info("Параметры: %s", json.dumps(params, ensure_ascii=False))
    timings: dict[str, float] = {}
    started = time.monotonic()

    async with httpx.AsyncClient(base_url=args.base_url, timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        try:
            await client.get("/openapi.json")
        except httpx.HTTPError as exc:
            raise MediaApiError(
                f"Media API недоступен на {args.base_url}: {exc}. Запустите tests.live.run_stack"
            ) from exc

        asset_id = await upload(client, headers, path, size)
        timings["upload_s"] = time.monotonic() - started
        await wait_asset_ready(client, headers, asset_id, timeout=args.asset_timeout)
        timings["asset_ready_s"] = time.monotonic() - started

        job = _check(
            await client.post(
                f"{API_PREFIX}/assets/{asset_id}/processing-jobs",
                headers=headers,
                json={"operation": "video_analysis", "schemaVersion": 1, "params": params},
            ),
            200,
            201,
            202,
        )
        job_id = UUID(str(job["id"]))
        log.info("Создана задача %s", job_id)
        processing_started = time.monotonic()
        job = await wait_job(client, headers, asset_id, job_id, timeout=args.timeout, db_progress=not args.no_db)
        timings["processing_s"] = time.monotonic() - processing_started

        output: dict[str, Any] = {
            "source": str(path),
            "asset_id": str(asset_id),
            "job_id": str(job_id),
            "status": job["status"],
            "failure_code": job.get("failureCode"),
            "params": params,
            "result": job.get("result"),
            "timeline": None,
            "transcript": None,
            "inference": None,
            "job": job,
        }
        for artifact in job.get("artifacts") or []:
            content = await download(client, headers, artifact["id"])
            if artifact["type"] == "timeline":
                output["timeline"] = [json.loads(line) for line in content.decode("utf-8").splitlines() if line.strip()]
            elif artifact["type"] == "transcript":
                output["transcript"] = json.loads(content)
            log.info("Скачан артефакт %s (%.1f KiB)", artifact["type"], len(content) / 1024)

    if not args.no_db:
        try:
            output["inference"] = summarize_calls(await _inference_calls(job_id))
        except Exception as exc:
            log.warning("Сводка inference_calls недоступна: %s", exc)
    timings["total_s"] = time.monotonic() - started
    output["timings"] = {key: round(value, 1) for key, value in timings.items()}
    return output


def _log_summary(output: dict[str, Any]) -> None:
    result = output.get("result") or {}
    log.info(
        "Итог: %s за %.0f с (обработка %.0f с), кадров %s из %s кандидатов, OCR %s, Vision %s, ошибок inference %s",
        output["status"],
        output["timings"]["total_s"],
        output["timings"].get("processing_s", 0),
        result.get("selected_frames_count"),
        result.get("candidates_count"),
        result.get("ocr_completed_count"),
        result.get("vision_completed_count"),
        result.get("failed_inferences_count"),
    )
    if output["failure_code"]:
        log.error("Код ошибки задачи: %s", output["failure_code"])
    for capability, item in (output.get("inference") or {}).items():
        log.info("  %s: %s вызовов %s, usage %s", capability, item["calls"], item["statuses"], item["usage"])


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="video_analysis через поднятый Media API")
    parser.add_argument("video", help="путь к видеофайлу")
    parser.add_argument(
        "--out",
        help="куда сохранить JSON; '-' — в stdout (по умолчанию рядом с видео), рядом .job.json и .transcript.json",
    )
    parser.add_argument("--profile", choices=sorted(PROFILES), default="fast", help="модели OCR/Vision/ASR")
    parser.add_argument("--mode", choices=("fast", "balanced", "accuracy"), default="fast", help="частота кадров")
    parser.add_argument("--content-type", choices=("general", "screen_share"), default="screen_share")
    parser.add_argument("--language", default="ru")
    parser.add_argument("--max-frames", type=int, help="лимит выбранных кадров (по умолчанию — лимит режима)")
    parser.add_argument("--start", type=float, help="начало диапазона, секунды")
    parser.add_argument("--end", type=float, help="конец диапазона, секунды")
    parser.add_argument("--no-transcription", action="store_true")
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--no-vision", action="store_true")
    parser.add_argument("--best-effort", action="store_true", help="частичный результат вместо падения задачи")
    parser.add_argument("--params", help="JSON-файл с params целиком (перекрывает остальные флаги)")
    parser.add_argument("--timeout", type=float, default=3600.0, help="ожидание задачи, секунды")
    parser.add_argument("--asset-timeout", type=float, default=600.0, help="ожидание проверки asset, секунды")
    parser.add_argument("--no-db", action="store_true", help="не читать прогресс и расход из БД")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--token", default=DEFAULT_TOKEN)
    parser.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    parser.add_argument("-v", "--verbose", action="store_true", help="подробные логи HTTP")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    logging.getLogger("httpx").setLevel(logging.INFO if args.verbose else logging.WARNING)

    path = Path(args.video)
    if not path.is_file():
        log.error("Файл не найден: %s", path)
        return 2

    try:
        output = asyncio.run(analyze(args, path, path.stat().st_size))
    except MediaApiError as exc:
        log.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        log.warning("Прервано. Задача в Media продолжает выполняться")
        return 130

    _log_summary(output)
    payload = json.dumps(output, ensure_ascii=False, indent=2, default=str)
    if args.out == "-":
        sys.stdout.write(payload + "\n")
    else:
        out = Path(args.out) if args.out else Path(args.video).with_suffix(".analysis.json")
        out.write_text(payload, encoding="utf-8")
        log.info("JSON с результатом: %s", out.resolve())
        _write_companions(out, output)
    return 0 if output["status"] == "succeeded" else 1


def _write_companions(out: Path, output: dict[str, Any]) -> None:
    """Рядом с общим JSON: артефакт transcript и ответ ``GET processing-jobs/{id}`` как есть."""

    stem = out.name.removesuffix(".json").removesuffix(".analysis")
    companions = {"job": output["job"], "transcript": output["transcript"]}
    for name, content in companions.items():
        if content is None:
            continue
        target = out.with_name(f"{stem}.{name}.json")
        target.write_text(json.dumps(content, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        log.info("%s: %s", name, target.resolve())


if __name__ == "__main__":
    sys.exit(main())
