# Live smoke / live e2e

Минимальные проверки **реальных** AI Tunnel / SpeechKit. Платные, **вне default CI**.

| Набор | Что доказывает | Файл |
|---|---|---|
| Adapter smoke | Контракт SDK ↔ провайдер | `test_aitunnel_smoke.py`, `test_speechkit_smoke.py` |
| Pipeline e2e | `fast`/direct + `accurate`/async через HTTP API + workers | `test_transcription_pipeline.py` |

## Модели (по умолчанию)

| Profile | Mode | Provider | Model |
|---|---|---|---|
| `fast` | `direct` | AI Tunnel | `whisper-1` |
| `accurate` | `async` | SpeechKit | `general` |

Переопределение: `TRANSCRIPTION_FAST_MODEL__*` / `TRANSCRIPTION_ACCURATE_MODEL__*` в `.env`.

## Запуск

Нужны: `docker compose up -d` (Postgres/Temporal/S3), реальные ключи в `.env`.

```bash
# Только adapter smoke
MEDIA_LIVE=1 uv run pytest tests/live/test_aitunnel_smoke.py tests/live/test_speechkit_smoke.py -m live_provider -v

# Полный live e2e (оба профиля) + smoke
MEDIA_LIVE=1 uv run pytest tests/live -m live_provider -v
```

Без `MEDIA_LIVE=1` все тесты skip. CI (`unit` + `integration`) их не запускает.

Требуются `AITUNNEL_API_KEY`, `SPEECHKIT_API_KEY`, `SPEECHKIT_FOLDER_ID`. Цель — совместимость контракта и wiring, не качество ASR и не нагрузка.
