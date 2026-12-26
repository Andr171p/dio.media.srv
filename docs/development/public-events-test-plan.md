# План тестирования публичных событий

Интегрирующиеся сервисы читают lifecycle Media из RabbitMQ (`dios.events`). HTTP GET остаётся fallback. Тесты следуют [стандартам Media](testing.md): каждый уровень закрывает свою гарантию, сценарии не копируются между unit / integration / E2E.

| Приоритет | Набор | Гарантия |
|---|---|---|
| P0 | Domain unit | Start/complete/fail/cancel регистрируют публичное событие один раз с `job_id`, `asset_id`, `namespace`, `operation` (`failure_code` у failed). `AssetReady` несёт `namespace` и `origin` для uploaded и generated. |
| P0 | Application unit | `start_processing_job` пишет `media.processing.job.started` в outbox. Повторный start событий не добавляет. Progress throttle, `force=True` и ошибка publisher не роняют вызывающий код. |
| P0 | Persistence | Outbox атомарно хранит обогащённый payload started/created вместе с job. Публичный payload не содержит spec/result/storage key. |
| P0 | Rabbit adapter | Envelope: `event_type`, `producer`, `payload`. Private events в брокер не уходят. Consumer queue получает `media.asset.ready`. |
| P0 | Resilience | Сбой publisher не помечает outbox processed; HTTP/БД уже содержат terminal-состояние, poll работает. |
| P0 | E2E | Upload → `media.asset.ready` (`origin=uploaded`); OCR job → `started` затем `succeeded`; generated artifact → `media.asset.ready` (`origin=generated`). GET job возвращает тот же terminal status. |
| — | Temporal / pipeline | Существующий drain без Rabbit не публикует public events; Temporal redelivery остаётся идемпотентным. |

Fan-out publish использует `mandatory=False`: отсутствие bound queue не должно крутить outbox retry.

## Команды проверки

```bash
uv run pytest tests/unit/domain/processing/test_events.py tests/unit/domain/assets/test_public_events.py tests/unit/application/processing/commands/test_start_job.py tests/unit/application/processing/test_progress.py tests/unit/infra/brokers/test_fanout_publisher.py
uv run pytest tests/integration/persistence/test_processing_outbox.py tests/integration/brokers/test_public_events.py tests/integration/security/test_apply_report.py tests/integration/deletion/test_storage_cleanup.py
uv run pytest tests/e2e/processing/test_public_events.py -m e2e
```

Для E2E нужны compose Postgres, Temporal, S3 и RabbitMQ. Integration adapter поднимает RabbitMQ через testcontainers.

## Контракт на проводе

- Exchange: topic `dios.events`, routing key `{event_type}.v{version}`.
- Публичные типы: `media.asset.ready|rejected|deleted`, `media.processing.job.started|succeeded|failed|cancelled|progressed`.
- Внутренние Temporal-события (`media.processing.job.created`, `cancellation_requested`, upload/deletion requested) остаются `Event` и в RabbitMQ не публикуются.
- `ProcessingJobProgressed` идёт мимо outbox, best-effort, `persist=False`.
