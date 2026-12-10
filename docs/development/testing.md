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
| Benchmarks | Скорость, качество, стоимость решения | Контракт API |

Не копировать один и тот же сценарий между уровнями: каждый уровень закрывает свою гарантию.

## Структура каталогов

```text
tests/
├── conftest.py
├── support/
│   ├── factories/      # построение доменных объектов
│   ├── fakes/          # stateful doubles портов
│   └── assertions/     # переиспользуемые проверки гарантий
├── fixtures/           # pytest plugins (Postgres, S3, auth, app)
├── resources/          # статические данные (audio, provider JSON, Temporal histories)
├── unit/
├── integration/
├── e2e/
├── load/
└── benchmarks/
```

Правила:

- один файл — одна функциональная область / гарантия;
- группировать по смыслу (`commands/`, `recognition/`), а не по каждому символу src;
- `conftest.py` — на ближайшей общей директории, без скрытых глобальных зависимостей;
- не создавать `utils/`-склад; имя модуля объясняет назначение;
- не импортировать test-модули друг из друга;
- тесты группировать по **поведению**, чтобы они переживали рефакторинг реализации.

## Code style

- В начале модуля — короткий docstring: какие гарантии проверяются и чем чреват их провал.
- У тест-кейсов — лаконичные docstring по необходимости.
- Type hints обязательны.
- Предпочитать stdlib; избегать magic numbers — константы с понятными именами.
- HTTP-статусы: `fastapi.status` в FastAPI-тестах, иначе `http.HTTPStatus`.
- Именование: `test_<behavior>_when_<condition>` или `test_<expected_outcome>`.
- Arrange / Act / Assert разделять пустыми строками; комментарии `# Arrange` не обязательны.
- Один сценарий на тест; несколько assert допустимы, если описывают один исход.

Плохо: проверять `repository.update.assert_called_once()` как единственную гарантию.  
Хорошо: прочитать сохранённое состояние и убедиться в статусе, result, events, отсутствии side effects.

Исключение: счётчик платных запросов (`recognizer.requests_count == 1`) — это бизнес-гарантия, не деталь реализации.

## Factories, fakes, mocks

| Double | Когда |
|---|---|
| Factory | Собрать валидный объект с явными overrides; без универсального `make_entity(**kwargs)` |
| Fake repository / storage / outbox | Unit application; возвращать **независимые snapshots**, не один mutable объект |
| Stub HTTP server | Integration HTTP-adapter с настоящим SDK |
| Spy recognizer | Контроль числа платных вызовов |
| Mock | Узкие взаимодействия; не мокать методы domain aggregate |
| Настоящий PostgreSQL / FFmpeg / Temporal test env | Integration-гарантии инфраструктуры |

Fake не должен воспроизводить весь PostgreSQL. Если fake раздувается — сценарий пора переносить в integration.

## Integration

- PostgreSQL той же major-версии, что stage; не SQLite.
- Для concurrency / outbox / реальных commit: независимые SQLAlchemy sessions, настоящий commit, проверка из **новой** session.
- Rollback-транзакция вокруг теста подходит не для всех сценариев — она скрывает commit-баги.
- Конкурентность: `asyncio.Barrier` / `Event`, row locks; **не** `asyncio.sleep` в надежде на порядок.
- Failpoints: wrapper вокруг порта («операция прошла → один раз потеряли ack»), без failpoints в production-коде.
- Проверять и ошибку операции, и «успех без подтверждения вызывающей стороне».

## Pytest и запуск

Markers: `unit`, `integration`, `e2e`, `load`, `benchmark`, `live_provider`, `security`, `concurrency`, `resilience`, `replay`, `slow`.

```bash
# Unit
uv run pytest tests/unit

# Integration без платных внешних вызовов
uv run pytest tests/integration -m "not live_provider"

# Coverage
uv run pytest tests/unit tests/integration \
  -m "not live_provider" \
  --cov=src \
  --cov-branch \
  --cov-report=term-missing
```

Используется `--import-mode=importlib` (одноимённые `test_*.py` в разных пакетах).  
`asyncio_mode` пока `auto`; переход на `strict` — отдельный follow-up после аудита существующих async-тестов.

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

## Closed gaps (Processing Foundations)

| Gap | Решение |
|---|---|
| `_ensure_asset_ready` | Workflow: resolve scan target → scan → apply report |
| `GENERATED` без `generated_by_job_id` | Domain `__post_init__` provenance invariant |
| Concurrent create `IntegrityError` | `create_processing_job` rollback + `find_reusable` |
| Relay без processing events | `ProcessingJobCreated` / `CancellationRequested` → Temporal dispatch |
