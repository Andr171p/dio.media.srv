# Стандарты тестирования Media Service

Каждый тест доказывает конкретную **гарантию** системы, а не просто выполняет участок кода. Покрытие строк само по себе не защищает от двойного платного inference, «залипшего» `RUNNING`, публикации после отмены или утечки артефактов чужой организации.

## Уровни тестов

| Уровень | Что доказывает | Чего не доказывает |
|---|---|---|
| Unit Domain | Бизнес-инварианты нельзя нарушить | SQL locks, HTTP, Temporal |
| Unit Application | Use cases принимают правильные решения с реальными aggregates и fake-портами | Атомарность PostgreSQL, конкурентные INSERT |
| Unit Algorithms | Алгоритмы корректны на граничных и property-based данных | Качество ASR на реальных записях |
| Integration Persistence | PostgreSQL обеспечивает атомарность, блокировки и ограничения | Полный пользовательский сценарий |
| Integration Adapters | Внешние протоколы и форматы обрабатываются правильно | Поведение настоящего AI-провайдера (для этого — `live_provider`) |
| Integration Temporal | Workflow управляет activities, retries и отменой | Прод-сеть и GitOps-обновление workers |
| E2E | Все части системы работают вместе | Нагрузка и стоимость |
| Load | Стабильность под нагрузкой | Корректность одиночного инварианта |
| Live smoke | Совместимость с реальным API провайдера | Нагрузка и качество ASR |
| Benchmarks | Скорость, качество, стоимость решения | Контракт API |

Не копировать один и тот же сценарий между уровнями: каждый уровень закрывает свою гарантию.

## Платные AI API: четыре независимых набора

| Набор | Провайдер | Назначение | Платные запросы |
|---|---|---|---|
| E2E | Controlled fake provider (HTTP simulator) | Корректность всего pipeline | Нет |
| Load | Simulated provider | Производительность Media | Нет |
| Live smoke | AI Tunnel / SpeechKit | Совместимость с реальным API | Минимально |
| Benchmarks | Реальные модели | Скорость, качество, стоимость | Да |

Так CI не зависит от баланса аккаунта, доступности модели, изменения цен и недетерминированности ASR. Реальные провайдеры проверяются отдельно от обязательного CI.

Подробности симулятора: [provider-simulator.md](provider-simulator.md).

README уровней:

- [tests/e2e/README.md](../../tests/e2e/README.md)
- [tests/load/README.md](../../tests/load/README.md)
- [tests/live/README.md](../../tests/live/README.md)
- [tests/benchmarks/README.md](../../tests/benchmarks/README.md)

### Правила для провайдеров

- В E2E/Load **не** подменять recognizers в application-коде. Поднимается HTTP-симулятор; Media ходит настоящими SDK/клиентами.
- Endpoints задаются конфигурацией (`AITUNNEL_BASE_URL`, `SPEECHKIT_STT_URL`, `SPEECHKIT_OPERATIONS_URL`).
- **Запрещено** `if settings.testing` внутри production application-команд.
- Реальные credentials в managed e2e/load не передавать.

## Структура каталогов

```text
tests/
├── conftest.py
├── support/
│   ├── factories/
│   ├── fakes/
│   ├── clients/            # HTTP media_client, eventually
│   ├── provider_simulator/ # AI Tunnel / SpeechKit / Yandex OCR
│   └── assertions/
├── fixtures/
├── resources/
│   └── temporal/histories/ # Replay fixtures (ocr/, transcription/)
├── unit/
│   └── contracts/         # Контракты провайдеров OCR и Vision
├── integration/
│   └── temporal/replay/
├── e2e/
│   ├── assets/
│   └── processing/
├── load/
├── benchmarks/
└── live/
```

Правила:

- один файл — одна функциональная область / гарантия;
- группировать по смыслу (`commands/`, `recognition/`), а не по каждому символу src;
- `conftest.py` — на ближайшей общей директории, без скрытых глобальных зависимостей;
- не создавать `utils/`-склад; имя модуля объясняет назначение;
- не импортировать test-модули друг из друга;
- тесты группировать по **поведению**, чтобы они переживали рефакторинг реализации;
- E2E не делить по domain/application/infra — тестируется сервис целиком.

## Code style

- В начале модуля — короткий docstring: какие гарантии проверяются и чем чреват их провал.
- Type hints обязательны.
- HTTP-статусы: `fastapi.status` в FastAPI-тестах, иначе `http.HTTPStatus`.
- Именование: `test_<behavior>_when_<condition>` или `test_<expected_outcome>`.
- Arrange / Act / Assert разделять пустыми строками.
- Один сценарий на тест; несколько assert допустимы, если описывают один исход.
- Ожидание состояния: `eventually(...)` с timeout, **не** `asyncio.sleep(N)` + assert.

Плохо: проверять `repository.update.assert_called_once()` как единственную гарантию.  
Хорошо: прочитать сохранённое состояние и убедиться в статусе, result, events, отсутствии side effects.

Исключение: счётчик платных запросов (`submission_count == 1`) — бизнес-гарантия.

## Factories, fakes, mocks

| Double | Когда |
|---|---|
| Factory | Собрать валидный объект с явными overrides |
| Fake repository / storage / outbox | Unit application; независимые snapshots |
| HTTP Provider Simulator | E2E / Load; настоящие SDK против контракта |
| Spy recognizer | Unit: контроль числа платных вызовов |
| Mock | Узкие взаимодействия; не мокать domain aggregate |
| PostgreSQL / FFmpeg / Temporal | Integration-гарантии инфраструктуры |

## Integration

- PostgreSQL той же major-версии, что stage; не SQLite.
- Для concurrency / outbox: независимые sessions, настоящий commit.
- Конкурентность: `asyncio.Barrier` / `Event`, row locks; не `asyncio.sleep` ради порядка.
- Failpoints: wrapper вокруг порта, без failpoints в production-коде.

## Pytest и запуск

Markers: `unit`, `integration`, `e2e`, `load`, `benchmark`, `live_provider`, `security`, `concurrency`, `resilience`, `replay`, `slow`.

```bash
# Unit
uv run pytest tests/unit

# Integration без платных внешних вызовов
uv run pytest tests/integration -m "not live_provider"

# Контракты провайдеров и replay сохранённых workflow
uv run pytest tests/unit/contracts tests/integration/temporal/replay

# E2E (нужен docker compose: postgres, temporal, s3)
uv run pytest tests/e2e -m e2e

# Live smoke + live e2e pipeline (реальные ключи, вне default CI)
# fast/direct (AI Tunnel whisper-1) + accurate/async (SpeechKit general)
MEDIA_LIVE=1 uv run pytest tests/live -m live_provider

# Coverage
uv run pytest tests/unit tests/integration \
  -m "not live_provider" \
  --cov=src \
  --cov-branch \
  --cov-report=term-missing
```

Default CI запускает `unit` с контрактами провайдеров и `integration` с Temporal replay.

E2E / load / live / benchmarks — отдельные прогоны. Без `MEDIA_LIVE=1` live-тесты skip.

Используется `--import-mode=importlib`.

## Регрессии

1. Воспроизвести ошибку минимальным тестом.  
2. Убедиться, что тест падает из-за этой ошибки.  
3. Исправить production-код (после согласования, если правка вне текущего scope).  
4. Убедиться, что тест проходит.  
5. Сохранить рядом с соответствующей гарантией.

## Запреты

- Не править `src/` ради удобства теста без согласования.
- Не мокать domain aggregate в application-тестах.
- Не полагаться на flaky retries вместо устранения недетерминизма.
- Не фиксировать SHA256 fingerprint во всех тестах — свойства равенства/различия + 1–2 golden vectors.
- Не обещать unit-тестами качество ASR на независимых чанках — это benchmarks.
- Не повторять все unit/integration сценарии через HTTP E2E.

## Closed gaps (Processing Foundations)

| Gap | Решение |
|---|---|
| `_ensure_asset_ready` | Workflow: resolve scan target → scan → apply report |
| `GENERATED` без `generated_by_job_id` | Domain logic `create_asset` provenance |
| Concurrent create unique violation | `UniqueConstraintViolationError` → reuse |
| Relay без processing events | `ProcessingJobCreated` / `CancellationRequested` → Temporal dispatch |
| Delete source vs active jobs | `AssetHasActiveProcessingError` (409) until job terminal |
| Delete artifact vs fingerprint reuse | Reuse only if artifacts still `READY`; unique index = unfinished only |
| Temp S3 after fail/cancel/success | `processing/{job_id}/` purge activity + `run_id` sibling GC |
