# Load

Нагрузка на **Media**, не на квоты AI. Провайдер — HTTP simulator с latency modes.

## Цель

- Throughput create/read/list и processing jobs
- Bottleneck: worker slots, FFmpeg, очередь Temporal
- Поведение при burst, cancel storm, деградации провайдера

## Запуск

```bash
# Control-plane smoke (API only)
uv run python -m tests.load.harness.run_smoke --start-api

# Ingestion time-to-ready (нужен ManagedStack)
uv run python -m tests.load.harness.run_ingestion_smoke

# Processing transcription (нужен stack + simulator)
k6 run tests/load/scenarios/processing-short.js

# Processing OCR (нужен stack + simulator + сгенерированный датасет)
uv run python -m tests.benchmarks.ocr.generate_dataset
k6 run tests/load/scenarios/processing-ocr.js

# RapidOCR inference micro-bench (без Temporal; нужны ONNX)
uv sync --group ocr --group test
uv run --group ocr --group test python tests/load/bench/ocr_inference.py
```

Профили: `tests/load/profiles/{smoke,baseline,soak,stress}.js`.

## Latency modes симулятора

| Mode | Назначение |
|---|---|
| instant | Предел своей инфраструктуры |
| normal | Условный I/O-bound |
| slow | Накопление очереди |
| degraded | 429/503 |

SpeechKit: отдельно submit latency и «время до ready» операции.

## Метрики

API RPS / latency / errors; jobs created/completed; e2e job duration; Temporal backlog (Temporal UI / Prometheus); worker RSS; duplicate provider calls (simulator counters).

Локальный мониторинг: `docker compose up` с Prometheus + Grafana (см. `docker/observability`).

## Micro-benches (`tests/load/bench`)

Локальные сравнения реализаций без k6 / полного стека:

```bash
# multipart sign strategies
uv run python tests/load/bench/sign_strategies.py

# OCR image preparation: Pillow vs pyvips (нужен --group imaging + libvips)
uv sync --group imaging --group test
uv run --group imaging --group test python tests/load/bench/image_preparation.py
```

Выводы по imaging: [docs/development/image-preparation.md](../../docs/development/image-preparation.md).

## Важно

- Уникальные asset/params на итерацию — иначе fingerprint reuse превратит load в чтение готовых jobs.
- Не измеряем скорость реальных моделей (это `tests/benchmarks`).
