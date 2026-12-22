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

### Video analysis

Бенчи подготовки `video_analysis`: формат кадров и cap стороны (`video_frame_encoding.py`), параллельная подготовка кадров/аудио и `skip_frame=NONREF` (`video_preparation.py`), формат промежуточного аудио WAV/FLAC/Opus (`audio_intermediate.py`). Нужен ffmpeg. Без `BENCH_VIDEO` используется синтетика, с ним — реальная запись (лучше screen share с текстом). Остальные `BENCH_*` описаны в docstring каждого скрипта. Отчёты складывайте в `tests/load/bench/out/` (в `.gitignore`).

```powershell
$env:BENCH_VIDEO = "<path>.mp4"
$env:BENCH_OUT = "tests/load/bench/out/video_frame_encoding.json"
$env:BENCH_OCR = "1"  # CER RapidOCR относительно PNG baseline
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/video_frame_encoding.py
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/video_preparation.py
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/audio_intermediate.py
```

Размер wire-контрактов Temporal на максимальном бюджете кадров проверяет unit-тест `tests/unit/infra/temporal/test_video_payload_limits.py`.

## Важно

- Уникальные asset/params на итерацию — иначе fingerprint reuse превратит load в чтение готовых jobs.
- Не измеряем скорость реальных моделей (это `tests/benchmarks`).

## Vision и смешанный OCR/Vision

При поднятом compose используйте managed simulation stack и установленные k6, libvips и тестовые зависимости. Короткий прогон Vision и длительный смешанный прогон запускаются одной командой с разными параметрами:

```bash
uv run --group test --group imaging --group onnx python -m tests.load.harness.run_ocr_load_session \
  --image-operations vision --rate 1 --duration 30s
uv run --group test --group imaging --group onnx python -m tests.load.harness.run_ocr_load_session \
  --image-operations mixed --rate 2 --duration 30m
```

Сессия проверяет успешность job, p95, dropped iterations и число HTTP-вызовов симулятора. Для стенда с большей задержкой доступна настройка `IMAGE_PREALLOCATED_VUS`. CSV и JSON в `tests/load/harness/reports/` сохраняют RSS workers Vision, OCR и фоновых процессов.

## Video analysis под нагрузкой

`run_video_load_session` поднимает managed simulation stack (как выше) и прогоняет один сценарий `video_analysis`. Синтетическое 1080p видео (`testsrc2` с инверсией яркости на каждый интервал отбора режима, синус в AAC) собирается ffmpeg и кэшируется в `%TEMP%/dio-media-load-video`; `MEDIA_LOAD_VIDEO` подменяет его своей записью. Каждая задача получает уникальный asset (remux с новым `comment`), поэтому fingerprint reuse не срабатывает.

| Сценарий | По умолчанию | Критерий |
|---|---|---|
| `heartbeat` | 4 задачи × 360 кадров (`accuracy`, 370 с), без OCR, один video worker | нет heartbeat timeout / повторов подготовки в истории Temporal, серверный интервал heartbeat < 30 с |
| `neighbor` | 3 задачи × 360 кадров + поток одиночных OCR/Vision 2 RPS, latency `normal` | p95 одиночных задач в окне fan-out ≤ 2.5× baseline |
| `soak` | 30 последовательных задач (`fast`, 90 с), OCR fast через RapidOCR | рост RSS и private bytes video и ocr-local workers между job 10 и последней < 5% |
| `concurrency` | 5 одновременных задач × 120 кадров (`balanced`, 240 с) | все задачи succeeded, все `inference_calls` терминальны, нет SQLAlchemy pool timeout в логах |

Клиент Yandex OCR ограничен 1 запросом/с на процесс (`YANDEX_OCR_REQUESTS_PER_SECOND`); `neighbor` и `concurrency` по умолчанию поднимают лимит до 20, чтобы мерить очереди Temporal и слоты workers, а не квоту. `--yandex-ocr-rps 0` возвращает production-значение. Размеры меняются `--jobs`, `--video-seconds`, `--mode`, `--max-frames`, `--latency`, `--single-rate`, `--single-seconds` (см. `--help`).

```powershell
uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.load.harness.run_video_load_session --scenario heartbeat
uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.load.harness.run_video_load_session --scenario neighbor
uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.load.harness.run_video_load_session --scenario soak --video-seconds 30
uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.load.harness.run_video_load_session --scenario concurrency
```

RapidOCR тратит около 6.5 с на 1080p кадр, поэтому `soak` с видео 90 с (22 кадра) идёт около часа; `--video-seconds 30` (8 кадров, около минуты на задачу) укладывает 30 задач примерно в 30 минут.

Сценарии запускать строго по одному (общие порты 18080/18181 и CPU), без фоновой нагрузки на машине (индексация IDE и т.п.): отчёт содержит загрузку CPU каждого процесса стека и системы (`cpu_percent`), по ней видно, насыщен ли хост. Вердикт PASS/FAIL печатается по каждому критерию; JSON-отчёт и каталог с CSV памяти и копиями логов стека пишутся в `tests/load/harness/reports/video-<scenario>-<stamp>*`. После остановки стека скрипт проверяет, что порты свободны и не осталось процессов, порождённых стеком.

Для разбора деградации `neighbor` отчёт раскладывает время одиночных задач по истории Temporal (`singles_activities`): очередь и выполнение activities, ожидание workflow tasks (`workflow_task_wait_sum_s`) и время вне workflow (`outside_workflow_s`: доставка outbox relay и видимость статуса). Скан логов считает предупреждения SDK `TMPRL1104` (workflow task дольше 5 с) по каждому worker.
