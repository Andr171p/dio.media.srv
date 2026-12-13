# Provider Simulator (Service Virtualization)

HTTP-сервис в `tests/support/provider_simulator/`, имитирующий контракты **AI Tunnel**, **Yandex SpeechKit** и **Yandex OCR**. Используется только в test environment (E2E / Load). Production-код ходит обычными клиентами; меняются лишь endpoints через env.

## Зачем

- Не тратить деньги и квоты на CI.
- Детерминированные transcript и timestamps для проверки merge.
- Сценарии ошибок (429, 503, invalid JSON, async operation failure).
- Счётчики запросов: обнаружение повторных платных POST.

## Источники контрактов (для разработки)

| Провайдер | Документация |
|---|---|
| AI Tunnel | OpenAI-совместимые Audio Transcriptions и Chat Completions для Vision. Базовый прод-URL по умолчанию: `https://api.aitunnel.ru/v1`. |
| OpenAI Audio | https://platform.openai.com/docs/api-reference/audio/createTranscription |
| Yandex SpeechKit STT v3 | https://yandex.cloud/ru/docs/speechkit/stt-v3/api-ref/ |
| Yandex Operations | https://yandex.cloud/ru/docs/api-design-guide/concepts/operation |

Симулятор воспроизводит **внешний HTTP-контракт**, а не Whisper/ASR внутри.

## Env overrides (Media → Simulator)

```text
AITUNNEL_BASE_URL=http://127.0.0.1:18181/v1
AITUNNEL_API_KEY=e2e-test-key

SPEECHKIT_STT_URL=http://127.0.0.1:18181
SPEECHKIT_OPERATIONS_URL=http://127.0.0.1:18181
SPEECHKIT_API_KEY=e2e-test-key
SPEECHKIT_FOLDER_ID=e2e-folder

YANDEX_OCR_ENDPOINT=http://127.0.0.1:18181/ocr/v1/recognizeText
YANDEX_OCR_API_KEY=e2e-test-key
YANDEX_OCR_FOLDER_ID=e2e-folder
```

Пути, которые Media вызывает (фиксированы в адаптерах):

- AI Tunnel: `POST {base}/audio/transcriptions`, `POST {base}/chat/completions`
- SpeechKit: `POST {stt}/stt/v3/recognizeFileAsync`, `GET {operations}/operations/{id}`, `GET {stt}/stt/v3/getRecognition?operation_id=`
- Yandex OCR: `POST {endpoint}` (`/ocr/v1/recognizeText`)

## Сценарии

```python
class ProviderScenario(StrEnum):
    SUCCESS = "success"
    SLOW = "slow"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    INVALID_RESPONSE = "invalid_response"
    OPERATION_FAILED = "operation_failed"
    RESPONSE_LOST = "response_lost"
```

Latency-профили для Load: `instant` (0–20 ms), `normal` (5–30 s искусственно сжатые в тестах), `slow`, `degraded`.

## Admin API (только тесты)

| Метод | Назначение |
|---|---|
| `POST /__admin/reset` | Сброс счётчиков и operations |
| `POST /__admin/scenario` | Установить сценарий / latency |
| `GET /__admin/counters` | `submission_count`, `active_requests`, … |

Vision возвращает детерминированный JSON и usage. `invalid_response` сохраняет HTTP 200 и usage, но нарушает контракт результата. `truncated_response` возвращает валидный JSON с `finish_reason=length`. `paused` удерживает вызов до смены сценария для проверок отмены и конкуренции. `last_vision_request` содержит модель, лимит токенов, размеры и SHA-256 инструкций.

Состояние keyed по API key. E2E processing suite — **serial**; fixture сбрасывает admin state между тестами.

## Изоляция и безопасность

- Симулятор живёт только в `tests/`; не деплоится.
- Реальные credentials в managed e2e/load не используются.
- Исходящий доступ к платным AI hosts блокировать на сетевом уровне желательно (документируется; в CI достаточно env на localhost).

## Запуск вручную

```bash
uv run uvicorn tests.support.provider_simulator.app:app --host 127.0.0.1 --port 18181
```
