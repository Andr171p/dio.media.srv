# Video analysis — результаты тестирования

Отчёт о проверке операции `video_analysis` (декабрь 2026). Тесты следуют [стандартам Media](testing.md).

## Итог

- Основной сценарий работает. Видео разбирается на значимые кадры и аудио, кадры уходят в OCR и Vision, аудио — в транскрипцию, результат собирается в таймлайн и транскрипт. Это подтверждено на всех уровнях: unit, integration, Temporal replay, E2E с симулятором провайдеров и живые вызовы AI Tunnel и Yandex Cloud.
- Поведение предсказуемо. Повторный одинаковый запрос возвращает готовый результат. Число платных вызовов ограничено бюджетом кадров (на кадр — OCR и Vision, плюс аудио). Все inference-вызовы закрываются, в том числе при сбое и отмене.
- Утечек памяти не найдено. На 30 последовательных задачах память video и ocr-local workers выходит на плато.
- Обязательный CI проходит локально: ruff, mypy, unit, integration, аудит зависимостей.
- Открытая проблема — fairness общих очередей. Под нагрузкой длинных видео одиночные OCR/Vision задачи замедляются в десятки раз. До исправления фичу стоит включать с ограничением числа одновременных видео-задач.

## Что проверено

| Уровень | Где | Гарантии | Результат |
|---|---|---|---|
| Unit | `tests/unit/application/video_analysis`, `tests/unit/application/video`, `tests/unit/infra/video`, `tests/unit/infra/temporal/test_video_payload_limits.py`, `tests/unit/application/inference` | Выбор кадров и coverage budget, таймстемпы, выбор дорожек, валидация manifest, размер Temporal payload, закрытие незавершённых inference-вызовов | весь suite: 685 passed, 1 xfail |
| Integration | `tests/integration/video`, `tests/integration/temporal/test_video_analysis_workflow.py` | Реальный декодер PyAV и FFmpeg: геометрия, лимиты, seek (включая MPEG-TS), синхронизация аудио; workflow с activities, retry и отменой | весь suite: 209 passed, 2 xfail |
| Temporal replay | `tests/integration/temporal/replay/test_video_analysis_replay.py` | Детерминизм сохранённой истории workflow | passed |
| E2E | `tests/e2e/processing/test_video_analysis.py` | Полный pipeline через API со всеми workers и симулятором провайдеров | 7/7 |
| Live smoke | `tests/live/test_video_analysis_smoke.py` | Совместимость с реальными API в профилях fast и accurate | 2/2 |
| Benchmarks | `tests/load/bench/video_*.py`, `audio_intermediate.py` | Гипотезы оптимизации подготовки (H1–H5) | см. ниже |
| Load | `tests/load/harness/run_video_load_session.py` | Heartbeat, fairness, память, PostgreSQL и S3 под нагрузкой | 3 из 4 PASS |

Ожидаемые xfail отмечают известные открытые вопросы, а не сбои:

- `manifest.py:103` принимает флаг `selection_budget_exhausted` ниже лимита кадров;
- `ProviderError` не переносит usage, поэтому при невалидном или обрезанном ответе провайдера расход не сохраняется.

### E2E (симулятор провайдеров, платных вызовов нет)

| Тест | Что доказывает |
|---|---|
| `test_multimodal_analysis_publishes_timeline_and_transcript` | Три сцены дают три кадра. Публикуются таймлайн и транскрипт. Ровно `2 × кадры + 1` платных вызовов |
| `test_silent_screen_share_publishes_partial_result_when_best_effort` | Без аудио при `best_effort` публикуется частичный результат с gap |
| `test_silent_video_fails_without_artifacts_when_strict` | При `strict` задача падает и не оставляет артефактов |
| `test_strict_failure_closes_every_unfinished_inference_call` | После сбоя все inference-вызовы закрыты (`failed`, код `abandoned`) |
| `test_non_video_asset_is_rejected_before_job_creation` | Не-видео отклоняется с 400 `unsupported_video_input`, вызовов провайдера нет |
| `test_time_range_limits_analysis_and_equivalent_request_reuses_result` | `time_range` ограничивает анализ. Эквивалентный запрос переиспользует результат |
| `test_transient_rate_limit_is_retried_and_workspace_is_purged` | 429 повторяется, временные файлы в S3 удаляются |

### Live smoke (реальные провайдеры)

Тест вырезает 16 секунд из записи корпоративной встречи (демонстрация экрана 1С) и анализирует диапазон 2–14 с. Стоимость прогона около 1 ₽.

| Профиль | Транскрипция | OCR | Vision | Наблюдения |
|---|---|---|---|---|
| fast | AI Tunnel whisper-1 | RapidOCR (локально) | AI Tunnel, fast | Те же 2 кадра. В OCR встречаются опечатки на мелком тексте. Vision точно описывает экран, но может искажать имена |
| accurate | SpeechKit async | Yandex OCR | выключен | Текст OCR чистый. Язык транскрипта `ru` |

Whisper возвращает язык `"russian"`, SpeechKit — `"ru"`. Нормализация языка — открытый вопрос.

Полный 26-минутный ролик живьём не прогонялся.

## Бенчмарки подготовки (H1–H5)

Запись встречи 1600×900 плюс синтетика 1080p и 4K, ноутбук. Абсолютное время зашумлено, соотношения от железа не зависят.

| Гипотеза | Результат | Вывод |
|---|---|---|
| H1. WebP/JPEG вместо PNG | Реальный кадр в PNG весит около 0.6 МБ, а не 2.5–4.5 МБ: 900 кадров = 532 МБ при бюджете 2 ГБ. JPEG Q92 4:4:4 в 2.8 раза меньше при той же скорости кодирования. WebP в 4–7 раз меньше, но кодируется в 8–13 раз дольше, и его не принимают Yandex OCR и AI Tunnel | Для 1080p выигрыш не нужен. JPEG имеет смысл только для 4K |
| H2. Cap стороны кадра в декодере | 1280 даёт CER OCR 20–36%, 1920 на 4K — 17%. 2560 для 4K экономит 45% объёма почти без потерь | Cap 1280/1920 для документов вреден, 2560 — только для 4K |
| H3. Параллельная подготовка + `skip_frame=NONREF` | Аудио занимает 0.5–0.7 с против 8–44 с на кадры, потолок выигрыша 2–5%. В записях демонстрации экрана нет B-frames, поэтому NONREF ничего не пропускает | Не внедрять. Узкое место — обработка кандидатов (5 с декодирования против 9–44 с подготовки), стоит профилировать |
| H4. Компактный контракт Temporal | План на 900/1500/2000 кадров с prompt 4000 символов весит 310/511/679 КБ при лимите 1.5 МБ | Реализовано и закреплено unit-тестом |
| H5. FLAC/Opus вместо WAV | FLAC bit-exact, но меньше только в 1.9 раза (2 ч — 120 МБ вместо 230), +3 с CPU на час аудио. Opus в 8–11 раз меньше, VAD совпадает на 99.6%, но кодирование стоит 110–170 с CPU на час | Выигрыш скромный. При внедрении FLAC обязателен `-sample_fmt s16` |

## Нагрузка на полном стеке (симулятор провайдеров)

| Сценарий | Условия | Результат |
|---|---|---|
| Heartbeat | 4 подготовки по 360 кадров 1080p, `VIDEO_WORKER_MAX_CONCURRENT_PREPARATIONS=2` | PASS. Нет timeout и повторных попыток. Максимальный интервал heartbeat 24.5 с при таймауте 30 с |
| Fairness | 3 видео по 360 кадров + одиночные OCR/Vision 2 RPS | FAIL. p95 одиночных задач 2.4 с без нагрузки и 82 с под нагрузкой (≈35×). Все задачи завершились |
| PostgreSQL и S3 | 5 видео одновременно | PASS. 1205 вызовов закрыты, timeout пула нет, пик 37 соединений из 100 |
| Память | 30 задач подряд (уменьшено до 30-секундных видео) | PASS. Между 10-й и 30-й задачей video +2.3%, ocr-local −3.9%. Пик video worker около 100 МБ на одну подготовку 1080p |

Fairness на ноутбуке хуже, чем будет на сервере: CPU был загружен на 97%, около 4 ядер занимал Docker. Но причина в устройстве очередей и от железа не зависит:

- видео занимает 12 пакетов на 8 слотов;
- одиночные задачи и кадры видео стоят в общей очереди лимитера Yandex OCR (1 rps на процесс);
- шаги workflow ждут processing worker.

## Сколько занимает анализ 30-минутного видео

Оценка собрана по замерам на ноутбуке. Целиком 30-минутное видео не прогонялось.

| Этап | fast (до 120 кадров) | accurate (~500–600 кадров) |
|---|---|---|
| Подготовка видео | ~1 мин | ~4–5 мин |
| Транскрипция (параллельно с кадрами) | whisper: ~1–3 мин | SpeechKit async: ~3–8 мин |
| OCR | RapidOCR: ~5–15 мин, узкое место | Yandex OCR при 1 rps: ≥10 мин, узкое место |
| Vision (параллельно с OCR) | ~1–2 мин | ~4–8 мин |
| **Итого** | **~5–15 мин** (без OCR ~3–5 мин) | **~15–20 мин** |

На сервере с отдельной инфраструктурой подготовка и локальный OCR будут быстрее в 1.5–3 раза. Время accurate определяется квотой Yandex OCR и от железа не зависит.

## Исправлено по результатам тестов

- Загрузка не-видео возвращала 500. Добавлена `UnsupportedVideoInputError` → 400 `unsupported_video_input`.
- Ответы Vision обрезались в режиме fast: на экранах с текстом не хватало 384 токенов. `max_output_tokens` поднят до 768.
- Inference-вызовы зависали в `running` после сбоя или отмены задачи. Добавлено закрытие незавершённых вызовов с кодом `abandoned`.
- Транскрипция fast падала с 413 (`request_rejected`) на записях длиннее ~13 минут: всё аудио уходило в whisper одним WAV при лимите 25 МБ. Найдено ручным прогоном 26-минутной записи. Теперь fast режет аудио по VAD на части до 10 минут без overlap, как accurate, но без требования word timestamps.
- Seek в MPEG-TS попадал на не-keyframe. Добавлен fallback на декодирование с начала.
- Windows-заглушка libmagic не распознавала MP4 (только для локальных тестов).
- Тесты устарели после рефакторинга `src/infra`: исправлены пути импорта и сортировка импортов.

## Открытые вопросы перед полным релизом

1. Fairness: отдельные очереди или приоритеты Temporal для видео, лимит доли слотов OCR/Vision под видео, раздельный бюджет Yandex OCR. До этого — ограничение числа одновременных видео-задач.
2. Квота Yandex OCR: выставить реальное значение вместо 1 rps.
3. Видео 4K: кадр больше 10 МБ отклонит Yandex OCR, больше 20 МБ — подготовка Vision. Переполнение бюджета кадров роняет задачу вместо сокращения выборки. Варианты: cap 2560 или JPEG для 4K.
4. Usage при обрезанном или невалидном ответе провайдера теряется. Предложение: поле `usage` в `ProviderError` и его сохранение при `INVALID_RESPONSE`.
5. Нормализация языка транскрипта (`"russian"` → `"ru"`).
6. `purge_processing_workspace` удаляет объекты по одному: 50–68 с на 360 кадров. Предложение: пакетный `DeleteObjects`.
7. Запас heartbeat около 5.5 с. Предложение: `max_heartbeat_throttle_interval` ≈ 10 с у video worker.
8. Проверить память в Linux-образе `video` на задачах по 120+ кадров (фрагментация glibc) и один раз прогнать живьём полную запись.
9. Если `video_analysis` уже развёрнут — защитить изменения workflow через `workflow.patched`.

## Как запустить

Нужны ffmpeg и libvips. Для E2E, load и integration — Docker. Для E2E и load поднимите compose (`docker compose up -d postgres rustfs temporal`).

```powershell
# Unit
uv run --group test --group imaging --group ocr --group video pytest tests/unit/application/video_analysis tests/unit/application/video tests/unit/infra/video tests/unit/infra/temporal/test_video_payload_limits.py tests/unit/application/inference

# Integration и replay (на Windows Ryuk у testcontainers не работает)
$env:TESTCONTAINERS_RYUK_DISABLED = "true"
uv run --group test --group imaging --group video pytest tests/integration/video tests/integration/temporal/test_video_analysis_workflow.py tests/integration/temporal/replay/test_video_analysis_replay.py

# E2E: managed stack + симулятор, платных вызовов нет
uv run --group test --group onnx --group imaging --group ocr --group video pytest tests/e2e/processing/test_video_analysis.py

# Live smoke: реальные ключи из .env (SpeechKit, AI Tunnel, Yandex OCR), стоимость около 1 ₽
$env:MEDIA_LIVE = "1"
$env:MEDIA_LIVE_VIDEO_PATH = "<путь к записи встречи>.mp4"
uv run --group test --group onnx --group imaging --group ocr --group video pytest tests/live/test_video_analysis_smoke.py -m live_provider
```

Бенчмарки подготовки и нагрузочные сценарии описаны в [tests/load/README.md](../../tests/load/README.md):

```powershell
$env:BENCH_VIDEO = "<путь к записи>.mp4"
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/video_frame_encoding.py
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/video_preparation.py
uv run --group test --group onnx --group imaging --group ocr --group video python tests/load/bench/audio_intermediate.py

# Сценарии: heartbeat | neighbor | soak | concurrency (строго по одному)
uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.load.harness.run_video_load_session --scenario heartbeat
```

### Локальная проверка CI

CI ставит для каждой проверки только свои группы зависимостей. Чтобы не ломать основной `.venv`, используйте отдельное окружение:

```powershell
# quality: ruff + mypy (группа dev)
$env:UV_PROJECT_ENVIRONMENT = "$env:TEMP\dio-ci\quality"
uv sync --locked --no-default-groups --group dev
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy

# unit (test imaging ocr video) и integration (test imaging video)
$env:UV_PROJECT_ENVIRONMENT = "$env:TEMP\dio-ci\unit"
uv sync --locked --no-default-groups --group test --group imaging --group ocr --group video
uv run --no-sync pytest tests/unit --cov

$env:UV_PROJECT_ENVIRONMENT = "$env:TEMP\dio-ci\integration"; $env:TESTCONTAINERS_RYUK_DISABLED = "true"
uv sync --locked --no-default-groups --group test --group imaging --group video
uv run --no-sync pytest tests/integration

# аудит
uvx --from zizmor==1.33.1 zizmor --offline --min-severity medium .github
uv audit --locked --all-groups --all-extras
```

На Windows `ruff format --check` может ругаться на файлы с CRLF (`line-ending = "lf"`, `core.autocrlf=true`). На CI checkout с LF, и при коммите Git тоже приводит файлы к LF, поэтому такие срабатывания ложные. Реальные расхождения форматирования видно на копии файлов с LF.
