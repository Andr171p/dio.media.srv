# Frame extraction

Операция `frame_extraction` достаёт кадры видео по явным timestamps и публикует их как generated assets. Inference здесь нет: это CPU decode на video worker.

## Контракт

`params`:

| Поле | Смысл |
|---|---|
| `timestamps_ms` | 1..32 меток. Перед fingerprint список сортируется и дедуплицируется |
| `video_stream_index` | необязательный индекс дорожки; иначе default, затем большее разрешение |
| `max_side` | длинная сторона кадра, по умолчанию 1920 |
| `format` | `jpeg` (по умолчанию) или `png` |

На create job фиксируется `ExtractFramesExecution`: hold-last, JPEG quality 90, subsample 4:4:4. Encoder берёт эти значения из execution, а не из live config.

Hold-last: для запрошенного `103000` при кадрах `100000` и `108000` возвращается кадр `100000`. В результате у каждого кадра есть `requested_ms` и `actual_ms`.

Timestamp больше `duration_ms` отклоняется после probe.

## Pipeline

1. Workflow на `media.processing` вызывает `media.video.extract_frames`.
2. Activity скачивает исходник, probe, извлекает кадры потоком и сразу пишет каждый файл на диск.
3. Кадры загружаются в `processing/{job_id}/result/frame-{ts}.jpg|png`.
4. Checkpoint `processing/{job_id}/extraction/manifest.json` публикуется через `upload_if_absent`. Retry той же job читает manifest и не декодирует повторно.
5. Общий `stage_and_publish` копирует каждый кадр в generated asset типа `frame:{requested_ms}` и завершает job.

В Temporal payload нет байтов изображений: activity возвращает только `ExtractFramesResult` и список `ArtifactStageSpec`.

## Запуск

Нужны API, `processing` worker, `video` worker, core, security и outbox. В `PROCESSING_ENABLED_OPERATIONS` должна быть `frame_extraction`.

```bash
uv sync --group imaging --group video
uv run python -m src.bootstrap.workers processing
uv run python -m src.bootstrap.workers video
```

Лимиты workspace: `FRAME_EXTRACTION_MAX_SOURCE_BYTES`, `FRAME_EXTRACTION_MAX_FRAMES_BYTES`, `FRAME_EXTRACTION_MAX_MANIFEST_BYTES`. Параллелизм decode общий с video analysis: `VIDEO_WORKER_MAX_CONCURRENT_ACTIVITIES`, `VIDEO_WORKER_MAX_CONCURRENT_PREPARATIONS`.

Пример job:

```json
{"operation": "frame_extraction", "params": {"timestamps_ms": [0, 1500, 8000], "format": "jpeg"}}
```

В `result` приходят `duration_ms` и кадры с `artifact.id`. Сами JPEG/PNG доступны как generated assets после READY.
