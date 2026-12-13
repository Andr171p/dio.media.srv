# Adding Processing Operations

Developer guide: как добавить новую processing operation (Vision, Document, …), опираясь на Processing + Inference Foundation.

OCR — первый пример direct-inference operation после transcription.

## Границы ответственности

| Слой | Ответственность |
|---|---|
| Processing Foundation | Job lifecycle, fingerprint, registry, outbox, workspace |
| Inference Foundation | Reserve / checkpoint / recovery / usage / ProviderError |
| Operation module | Spec, Execution, Result, prepare, invoke, publication |
| Temporal | Workflow lifecycle, activities, queue routing |
| Infra adapters | Provider SDK / HTTP / локальные движки |

Не дублируйте reservation, optimistic locking и envelope persistence в operation-коде — используйте `execute_direct_inference` / async-аналоги.

## Стандартная структура

```text
src/application/<op>/
  dtos.py          # Spec, Execution, Result
  operations.py    # prepare_<op>, OPERATION name
  commands.py      # invoke / merge
  publication.py   # finalize → stage → publish
  recognizer.py    # Protocol
  config.py
  exceptions.py

src/infra/temporal/
  activities/<op>.py
  workflows/<op>.py
  dependencies/<op>.py

src/api/dependencies/<op>.py   # register_operation
src/bootstrap/workers/<op>.py
```

## Контракты

1. **Spec** — вход API (`ProcessingSpec`), стабильный для fingerprint.
2. **Execution** — зафиксированные ModelRef / route на create job; не читать live config при invoke.
3. **Result** — summary на `ProcessingJob.result`; полный артефакт в generated Asset JSON.
4. **ModelRef** — `provider` + `id`, без скрытых default из adapter config при вызове.

## Регистрация

```python
operations.register_operation(OP, SpecType)(partial(prepare_op, config=OpConfig()))
```

Вызвать из API lifespan. Добавить operation в `PROCESSING_ENABLED_OPERATIONS` и `WORKFLOW_ROUTES`.

## Direct inference шаблон

```python
return await execute_direct_inference(
    target,
    prepare=prepare,
    invoke=partial(recognizer.recognize, model=execution.model.id, ...),
    envelope_store=envelope_store,
    scope=scope,
)
```

`prepare` валидирует вход **до** reserve. Повтор той же attempt не должен вызывать платную модель повторно.

## Publication

1. Finalize: envelope → `processing/{job_id}/result/<artifact>.json`
2. Stage: immutable copy → `assets/{generated_id}/...` + quarantine Asset
3. Security scan → READY
4. Publish: `complete_processing_job` + artifacts + outbox
5. Purge workspace (best-effort; ошибка не откатывает SUCCEEDED)

## Temporal

- Workflow: start → invoke → finalize → stage → ensure ready → publish → purge
- Cancel / fail ветки как в Transcription/OCR
- Provider-specific queues (CPU vs cloud) через `task_queue` на activity
- Перед несовместимым рефакторингом workflow — replay histories

## Тестирование

См. [testing.md](testing.md). Кратко:

- Unit: Spec/prepare/commands + Fake protocol
- Не дублировать матрицу Inference Foundation
- Integration: Fake recognizer + PG/S3 для INT-сценариев операции
- Temporal: time-skipping + fake activities
- E2E: Provider Simulator, без платных credentials
- Replay: histories в `tests/resources/temporal/histories/`

## Definition of Done (операция)

- [ ] Application contracts + prepare + command
- [ ] Publication + Temporal workflow + worker bootstrap + API registry
- [ ] Unit + provider contracts (без cloud $)
- [ ] Integration INT-сценарии операции
- [ ] Temporal workflow tests
- [ ] E2E happy path / fail / cancel
- [ ] Ops: env example, queues, enabled_operations
- [ ] Docs / observability notes
