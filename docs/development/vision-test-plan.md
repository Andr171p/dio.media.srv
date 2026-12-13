# План тестирования Vision

| Приоритет | Набор | Гарантия |
|---|---|---|
| P0 | Application unit | Job фиксирует модель, инструкции и лимиты. Дедупликация учитывает параметры анализа. |
| P0 | Provider contracts | Реальный SDK формирует корректный HTTP-запрос, не повторяет платный POST и отклоняет неполные ответы. |
| P0 | Integration | PostgreSQL, S3 и симулятор подтверждают учёт вызова, восстановление из checkpoint и идемпотентную публикацию. |
| P0 | Temporal и E2E | Workflow соблюдает terminal transitions, retry и cancellation. Публичный API публикует артефакт с изоляцией scope. |
| P0 перед релизом | Live smoke | Каждая настроенная модель принимает schema и изображение через реальный endpoint. |
| P1 | Quality benchmark | 20 разрешённых изображений, оценка визуальных фактов и поведения на недоверенных инструкциях по фиксированной рубрике. |
| P1–P2 | Load и soak | Параллельные Vision/OCR на симуляторе, контроль ошибок, задержек, повторных вызовов и памяти. |

Тесты следуют [стандартам Media](testing.md). Общие гарантии reservation, конкурентного создания job и outbox проверяются существующим suite Processing Foundation.

## Команды проверки

```bash
uv run --group test --group imaging pytest tests/unit/application/vision tests/unit/infra/aitunnel/vision tests/unit/imaging/test_vision_preparation.py tests/contracts/vision
uv run --group test pytest tests/integration/vision tests/integration/temporal/test_direct_processing_workflow.py tests/temporal/replay/test_vision_replay.py
uv run --group test --group imaging --group onnx pytest tests/e2e/processing/test_vision.py
MEDIA_LIVE=1 uv run --group test --group imaging pytest tests/live/test_aitunnel_vision_smoke.py
```

Для E2E требуются compose, libvips и тестовые endpoints. Платные smoke и benchmark запускаются по явному opt-in. Как запускать и оценивать профили описано в [Vision benchmark](../../tests/benchmarks/vision/README.md).

## Открытые гарантии перед релизом

- Inference Foundation пока не принимает известный usage из ошибки провайдера. Регрессии для HTTP 200 с невалидным и обрезанным результатом отмечены `xfail(strict=True)`.
- Невалидная цена сейчас приводит к потере корректных token metrics. Регрессии для тела и заголовка отмечены `xfail(strict=True)`.
- В Vision отсутствует отдельная cloud egress policy. Проверка отклонения вызова требует определения и реализации этой политики.
- При отмене после отправки запроса usage подтверждается только при полученном ответе. Отдельная гарантия сохранения уже известного usage при отмене требует согласованной семантики Inference Foundation.
- Нужен замер на stage с реальными моделями, ручной разметкой качества и наблюдением памяти workers при длительном прогоне.
