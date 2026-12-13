"""Benchmark runner: RapidOCR vs Yandex OCR на dios-ocr-v1.

Примеры:
    # Только RapidOCR (нужны ONNX модели)
    uv run --group ocr python -m tests.benchmarks.ocr.runner --providers rapidocr

    # Yandex (платно, MEDIA_LIVE=1)
    MEDIA_LIVE=1 uv run python -m tests.benchmarks.ocr.runner --providers yandex_cloud

    # Оба + отчёт в docs
    MEDIA_LIVE=1 uv run --group ocr python -m tests.benchmarks.ocr.runner \\
      --providers rapidocr,yandex_cloud --write-docs
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from tests.benchmarks.ocr.metrics import (
    SampleMetrics,
    character_error_rate,
    exact_identifier_match,
    summarize,
    word_error_rate_tokens,
)

ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "datasets" / "dios-ocr-v1"
REPORTS = ROOT / "reports"
DOCS_REPORT = Path(__file__).resolve().parents[3] / "docs" / "development" / "ocr-benchmark-report.md"


def _load_manifest() -> list[dict]:
    rows: list[dict] = []
    with (DATASET / "manifest.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            rows.append(json.loads(line))
    return rows


def _prepared_from_png(path: Path):
    from src.application.imaging.dtos import PreparedImage

    content = path.read_bytes()
    # Prefer Pillow for portable decode in benchmark harness.
    from io import BytesIO

    from PIL import Image

    image = Image.open(BytesIO(content))
    width, height = image.size
    return PreparedImage(content=content, mime_type="image/png", width=width, height=height)


async def _run_rapidocr(samples: list[dict]) -> list[SampleMetrics]:
    from src.infra.ocr.rapidocr import RapidOcrConfig, RapidOcrRecognizer

    config = RapidOcrConfig()
    if not config.detection_model_path.is_file():
        raise FileNotFoundError(f"RapidOCR models missing under {config.model_dir}")

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bench-rapidocr")
    recognizer = RapidOcrRecognizer(config, executor=executor)
    rows: list[SampleMetrics] = []

    try:
        for sample in samples:
            gt = json.loads((DATASET / sample["ground_truth"]).read_text(encoding="utf-8"))
            image = _prepared_from_png(DATASET / sample["image"])
            started = time.perf_counter()
            failed = False
            text = ""
            try:
                response = await recognizer.recognize(
                    image,
                    model=config.model_revision,
                    languages=tuple(sample.get("languages") or ("en", "ru")),
                )
                text = response.result.text
            except Exception as exc:  # noqa: BLE001 — benchmark собирает failure rate
                failed = True
                text = f"<error:{type(exc).__name__}>"
            elapsed_ms = (time.perf_counter() - started) * 1000
            rows.append(
                SampleMetrics(
                    sample_id=sample["id"],
                    category=sample["category"],
                    provider="rapidocr",
                    cer=0.0 if failed else character_error_rate(gt["text"], text),
                    wer=0.0 if failed else word_error_rate_tokens(gt["text"], text),
                    identifier_recall=0.0 if failed else exact_identifier_match(gt.get("identifiers") or [], text),
                    elapsed_ms=elapsed_ms,
                    empty_false_positive=bool(not gt["text"].strip() and text.strip()),
                    failed=failed,
                    text=text,
                )
            )
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    return rows


async def _run_yandex(samples: list[dict]) -> list[SampleMetrics]:
    from pydantic import SecretStr

    from src.infra.yandex_cloud.ocr.config import YandexOcrConfig
    from src.infra.yandex_cloud.ocr.sync import YandexOcrRecognizer

    if not os.getenv("YANDEX_OCR_API_KEY"):
        raise RuntimeError("YANDEX_OCR_API_KEY required for yandex_cloud benchmark")

    recognizer = YandexOcrRecognizer(YandexOcrConfig())  # type: ignore[call-arg]
    rows: list[SampleMetrics] = []

    for sample in samples:
        gt = json.loads((DATASET / sample["ground_truth"]).read_text(encoding="utf-8"))
        image = _prepared_from_png(DATASET / sample["image"])
        # Yandex sync recognizer expects prepared PNG/JPEG content.
        from src.application.imaging.dtos import PreparedImage

        if image.mime_type not in {"image/png", "image/jpeg"}:
            image = PreparedImage(content=image.content, mime_type="image/png", width=image.width, height=image.height)

        started = time.perf_counter()
        failed = False
        text = ""
        try:
            response = await recognizer.recognize(
                image,
                model="page",
                languages=tuple(sample.get("languages") or ("en", "ru")),
            )
            text = response.result.text
        except Exception as exc:  # noqa: BLE001
            failed = True
            text = f"<error:{type(exc).__name__}>"
        elapsed_ms = (time.perf_counter() - started) * 1000
        rows.append(
            SampleMetrics(
                sample_id=sample["id"],
                category=sample["category"],
                provider="yandex_cloud",
                cer=0.0 if failed else character_error_rate(gt["text"], text),
                wer=0.0 if failed else word_error_rate_tokens(gt["text"], text),
                identifier_recall=0.0 if failed else exact_identifier_match(gt.get("identifiers") or [], text),
                elapsed_ms=elapsed_ms,
                empty_false_positive=bool(not gt["text"].strip() and text.strip()),
                failed=failed,
                text=text,
            )
        )

    return rows


def _write_docs(report: dict[str, object]) -> None:
    lines = [
        "# OCR Benchmark Report (dios-ocr-v1)",
        "",
        "Синтетический корпоративный датасет (1С-подобные формы, browser errors, таблицы, код, документы).",
        "Без клиентских/персональных данных.",
        "",
        f"- Generated at: `{report['generated_at']}`",
        f"- Samples: **{report['samples']}**",
        "",
    ]
    for provider, summary in report["providers"].items():
        lines.extend(
            [
                f"## {provider}",
                "",
                f"- CER mean: **{summary['cer_mean']:.4f}**",
                f"- WER mean: **{summary['wer_mean']:.4f}**",
                f"- Exact identifier recall: **{summary['identifier_recall_mean']:.4f}**",
                f"- Latency p50 ms: **{summary['latency_ms_p50']:.1f}**",
                f"- Failed: **{summary['failed']}**",
                f"- Empty false positive rate: **{summary['empty_false_positive_rate']:.4f}**",
                "",
                "### By category",
                "",
            ]
        )
        for category, stats in summary["by_category"].items():
            lines.append(
                f"- `{category}` (n={stats['n']}): CER={stats['cer_mean']:.4f}, "
                f"WER={stats['wer_mean']:.4f}, id_recall={stats['identifier_recall_mean']:.4f}"
            )
        lines.append("")

    lines.extend(
        [
            "## Выводы",
            "",
            report.get(
                "conclusions",
                "Заполняется после прогона. Сравнивать identifier recall на 1C/browser-error "
                "важнее, чем общий CER: ошибка в коде ERR-10427 критичнее нескольких опечаток.",
            ),
            "",
            "## Как воспроизвести",
            "",
            "```bash",
            "uv run python -m tests.benchmarks.ocr.generate_dataset",
            "MEDIA_LIVE=1 uv run --group ocr python -m tests.benchmarks.ocr.runner \\",
            "  --providers rapidocr,yandex_cloud --write-docs",
            "```",
            "",
        ]
    )
    DOCS_REPORT.write_text("\n".join(lines), encoding="utf-8")


async def _amain(args: argparse.Namespace) -> None:
    if not (DATASET / "manifest.jsonl").is_file():
        from tests.benchmarks.ocr.generate_dataset import generate

        generate()

    samples = _load_manifest()
    if args.limit:
        samples = samples[: args.limit]

    providers = [item.strip() for item in args.providers.split(",") if item.strip()]
    report: dict[str, object] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "samples": len(samples),
        "providers": {},
        "raw": {},
    }

    for provider in providers:
        if provider == "rapidocr":
            rows = await _run_rapidocr(samples)
        elif provider == "yandex_cloud":
            if os.getenv("MEDIA_LIVE") != "1":
                raise SystemExit("Set MEDIA_LIVE=1 for paid Yandex OCR benchmark")
            rows = await _run_yandex(samples)
        else:
            raise SystemExit(f"Unknown provider: {provider}")

        summary = summarize(rows)
        report["providers"][provider] = summary
        report["raw"][provider] = [asdict(row) for row in rows]

    REPORTS.mkdir(parents=True, exist_ok=True)
    out = args.out or (REPORTS / f"ocr-bench-{int(time.time())}.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "raw"}, ensure_ascii=False, indent=2))

    if args.write_docs:
        _write_docs(report)
        print(f"Wrote docs report → {DOCS_REPORT}")


def main() -> None:
    parser = argparse.ArgumentParser(description="OCR quality/perf benchmark")
    parser.add_argument("--providers", default="rapidocr", help="Comma-separated: rapidocr,yandex_cloud")
    parser.add_argument("--limit", type=int, default=0, help="Optional sample limit")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--write-docs", action="store_true")
    args = parser.parse_args()
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
