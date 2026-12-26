# Локальное окружение

Требования: Docker Desktop с Compose v2.24+ (поддержка `include`).

## Запуск одной командой

```bash
cp .env.example .env
docker compose up -d
```

Compose подключает сервисы из `docker/*.docker-compose.yml` через `include`.
Настройки — в `.env`; версии образов зафиксированы в compose-файлах.

| Сервис | Адрес |
|---|---|
| PostgreSQL | `localhost:5435` (media / media, БД `media`) |
| Temporal gRPC | `localhost:7233` |
| Temporal UI | http://localhost:8088 |
| CDN (nginx) | http://localhost:8090 |
| RustFS S3 API | http://localhost:9000 |
| RustFS Console | http://localhost:9001 (media / media-dev-secret) |
| ClamAV (clamd) | `localhost:3310` |
| RabbitMQ AMQP | `localhost:5672` (media / media) |
| RabbitMQ Management | http://localhost:15672 |

Остановка: `docker compose down`. Данные сохраняются в named volumes.

## Запуск приложения

После `docker compose up -d` и `cp .env.example .env`:

```bash
# API / media / processing — без VAD
uv sync
# OCR / image preparation — Pillow + pyvips (нужен системный libvips)
uv sync --group imaging
# OCR engine
uv sync --group ocr
# transcription / e2e — shared ONNX runtime (+ Silero weights отдельно)
uv sync --group onnx

uv run alembic upgrade head

# API (ASGI entrypoint: src.api:app)
uv run uvicorn src.api:app --host 0.0.0.0 --port 8000 --no-access-log --reload

# Temporal workers и outbox relay — в отдельных терминалах
# production: один процесс/pod на queue; media — только local/e2e helper
uv run python -m src.bootstrap.workers core
uv run python -m src.bootstrap.workers storage
uv run python -m src.bootstrap.workers security
# uv run python -m src.bootstrap.workers processing
# нужен --group onnx и SILERO_VAD_MODEL_PATH (см. tests/resources/README.md)
# uv run python -m src.bootstrap.workers transcription
uv run python -m src.bootstrap.outbox
```

OpenAPI: http://localhost:8000/docs

Для pyvips на Windows: `winget install libvips.libvips` и PATH к `vips-dev-*/bin`. На Linux: пакет `libvips42` (или аналог дистрибутива). Выбор backend и цифры бенча: [image-preparation.md](image-preparation.md).

В Docker/CI тот же entrypoint: `uvicorn src.api:app --host 0.0.0.0 --port 8000 --no-access-log` (без `--reload`).

### Vision worker

Добавьте `vision` в список `PROCESSING_ENABLED_OPERATIONS` для API. Запустите общий `processing` worker, core, security и outbox relay. Для `vision` worker задайте `AITUNNEL_API_KEY` и установите libvips, как для OCR.

```bash
uv run --group imaging python -m src.bootstrap.workers vision
```

Для готового image asset отправьте `{"operation":"vision","params":{}}` в существующий endpoint создания processing job. Режим по умолчанию — `balanced`, язык результата — `ru`. В `params` доступны `mode` (`fast`, `balanced`, `accuracy`), `language` (двух- или трёхбуквенный код) и необязательный `prompt`.

В `result` задания возвращаются `kind` и `description`. Полный результат с `observations` и `limitations` доступен как `vision.json` по ID артефакта типа `vision`. Артефакт проходит проверку безопасности перед завершением задания.

### Video worker и frame extraction

Для `video_analysis` и `frame_extraction` добавьте операцию в `PROCESSING_ENABLED_OPERATIONS`. Нужны `processing` worker, `video` worker, core, security и outbox. Video worker требует `--group video` и `--group imaging` (PyAV + libvips).

```bash
uv run --group imaging --group video python -m src.bootstrap.workers video
```

`frame_extraction` принимает `timestamps_ms` и публикует кадры как assets `frame:{requested_ms}`. Подробности контракта: [frame-extraction.md](frame-extraction.md).

### Контейнеры приложения

Два Docker target’а из одного `Dockerfile`:

| Target | Назначение | Extra groups / system deps |
|---|---|---|
| `api` (default) | API, media/processing/security workers, outbox, миграции | нет |
| `transcription` | только transcription worker | `--group onnx` + `ffmpeg` + `/models/silero_vad.onnx` |

```bash
# API / общие workers (default stage)
docker build -t dio-media-srv:local .
# Transcription worker
docker build --target transcription -t dio-media-srv:transcription .
```

```bash
docker run --rm --env-file .env.container dio-media-srv:local alembic upgrade head
docker run --rm --env-file .env.container -p 8000:8000 dio-media-srv:local
docker run --rm --env-file .env.container dio-media-srv:local python -m src.bootstrap.workers core
docker run --rm --env-file .env.container dio-media-srv:local python -m src.bootstrap.workers storage
docker run --rm --env-file .env.container dio-media-srv:local python -m src.bootstrap.workers security
docker run --rm --env-file .env.container dio-media-srv:local python -m src.bootstrap.outbox
docker run --rm --env-file .env.container dio-media-srv:transcription
```

Подготовьте `.env.container` с адресами PostgreSQL, S3, Temporal, ClamAV, RabbitMQ и IAM, доступными из контейнера. Если инфраструктура работает в Compose, подключите контейнер к её сети и используйте имена сервисов и внутренние порты (`RABBIT_HOST=rabbit`, `RABBIT_PORT=5672`).

GitHub Actions собирает и сканирует **default** (`api`) образ в PR. Transcription image публикуйте отдельным `--target transcription` в deploy/GitOps.

### Health и телеметрия

- `/health/live` проверяет, что API отвечает.
- `/health/startup` возвращает 200 после запуска приложения.
- `/health/ready` проверяет PostgreSQL и доступ к бакету `S3_BUCKET` через `HeadBucket`. До запуска, во время остановки или при недоступности зависимости endpoint возвращает 503.

DDF добавляет `X-Request-ID` к ответам API. Для JSON-логов передайте `LOG_FORMAT=json` всем процессам. Чтобы включить экспорт трейсов и метрик, задайте `OBSERVABILITY_ENABLED=true`, `OTEL_SERVICE_NAME` и `OTEL_EXPORTER_OTLP_ENDPOINT` с адресом HTTP-приёмника OTLP. Используйте отдельное имя для API, воркеров и relay. При выключенной телеметрии OpenTelemetry providers не создаются. Health-запросы исключены из трассировки FastAPI.

## Архитектура storage / CDN

```text
Браузер / клиент
    │  GET/PUT presigned  →  http://localhost:8090/<originals>/...
    │  GET /media/<key>?token&expires  (secure_link)
    ▼
nginx (cdn)  ──proxy──►  RustFS (S3)
    │                      ├── media-originals  (только signed)
    │                      └── media-renditions (anon read внутри Docker)
```

- **Оригиналы** — клиент получает presigned URL с `Host` = `S3_PUBLIC_ENDPOINT_URL` (CDN).
  Nginx пробрасывает запрос без буферизации; подпись проверяет RustFS.
- **Производные** (`/media/...`) — бэкенд подписывает `secure_link` общим `CDN_SECRET`;
  nginx кеширует ответы (в т.ч. Range / slice для видео).

С хоста SDK ходит в `S3_ENDPOINT_URL` (прямой RustFS). В presigned URL для браузера
указывайте `S3_PUBLIC_ENDPOINT_URL`.

## Полезные команды

```bash
docker compose ps
docker compose logs -f cdn rustfs postgres temporal clamav rabbit
docker compose up -d postgres rustfs storage-init cdn   # только storage-слой
curl -fsS http://localhost:8090/healthz
# ClamAV: PING → PONG (первый старт может занять несколько минут — качает сигнатуры)
(echo PING; ) | nc localhost 3310
```
