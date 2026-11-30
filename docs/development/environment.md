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

Остановка: `docker compose down`. Данные сохраняются в named volumes.

## Запуск приложения

После `docker compose up -d` и `cp .env.example .env`:

```bash
uv sync
uv run alembic upgrade head

# API (ASGI entrypoint: src.api:app)
uv run uvicorn src.api:app --host 0.0.0.0 --port 8000 --reload

# Temporal workers и outbox relay — в отдельных терминалах
uv run python -m src.bootstrap.workers
uv run python -m src.bootstrap.outbox
```

OpenAPI: http://localhost:8000/docs

В Docker/CI тот же entrypoint: `uvicorn src.api:app --host 0.0.0.0 --port 8000` (без `--reload`).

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
docker compose logs -f cdn rustfs postgres temporal clamav
docker compose up -d postgres rustfs storage-init cdn   # только storage-слой
curl -fsS http://localhost:8090/healthz
# ClamAV: PING → PONG (первый старт может занять несколько минут — качает сигнатуры)
(echo PING; ) | nc localhost 3310
```
