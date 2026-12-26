# E2E

Проверяет **пользовательские гарантии** через публичный HTTP API на полностью поднятом Media (API + outbox relay + Temporal workers) против **Provider Simulator**. Платных вызовов AI нет.

## Что нужно

1. Docker compose: Postgres, Temporal, S3 (RustFS), RabbitMQ — см. корневой `docker-compose.yml`.
2. Опционально Prometheus/Grafana — `docker/prometheus` + `docker/grafana`.

```bash
docker compose up -d
uv sync --group test --group imaging --group onnx
uv run pytest tests/e2e -m e2e -v
```

Managed stack поднимает API (`:18080`), media/processing/transcription/OCR/Vision workers, outbox relay и provider simulator (`:18181`). Для OCR и Vision нужен libvips. Silero VAD задаётся через `SILERO_VAD_MODEL_PATH` (см. `tests/resources/README.md`). Managed E2E передаёт тестовые ключи симулятору.

Внешний стенд: `MEDIA_E2E_BASE_URL` + `MEDIA_E2E_TOKEN`.

## Структура

```text
e2e/
├── assets/          # upload → READY → download/delete
├── processing/      # transcription P0 гарантии
├── harness/         # ManagedStack, workers, env
└── conftest.py
```

Processing-тесты **serial** (общий simulator state). Не гонять через xdist.

## Что проверяем (P0)

- Direct (AI Tunnel) и Async (SpeechKit) transcription
- Длинная запись: chunking + merge
- Повторный create / reuse результата
- Отмена, ошибка чанка, recovery worker, outbox redelivery
- Потеря ответа провайдера без повторного платного POST
- Межорганизационная изоляция
- Security rejection
- Public lifecycle events on RabbitMQ with HTTP poll fallback

Не дублируем unit/integration через HTTP.

## Выводы / диагностика

При падении смотреть `tests/e2e/.logs/` (api, workers, relay, simulator) и counters симулятора (`GET /__admin/counters`). Ожидание статусов — через `eventually`, не фиксированный `sleep`.
