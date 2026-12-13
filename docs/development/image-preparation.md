# Image preparation: Pillow vs pyvips

Выбор backend для OCR image preparation (`src/infra/imaging`): decode → EXIF/autorot → color normalize → flatten alpha → PNG encode.

## Решение

**Предпочтительный backend: pyvips (libvips).**

Pillow оставляем как эталон/фолбэк и для генерации fixtures в бенчах. Для worker path OCR — pyvips.

## Почему

Нагрузочный bench `tests/load/bench/image_preparation.py` (Windows, libvips 8.18.8, pyvips 3.2.0, Pillow 13.0.0; warmup=2, repeat=9; синтетические JPEG/PNG/WEBP):

| Сценарий (c=1) | Pillow p95 | pyvips p95 | Ускорение | Pillow rssΔ | pyvips rssΔ |
|---|---:|---:|---:|---:|---:|
| JPEG 2048 | 76 ms | 31 ms | ~2.4× | 17 MB | 14 MB |
| PNG 2048 | 87 ms | 30 ms | ~2.9× | 116 MB | 10 MB |
| WEBP 2048 | 154 ms | 80 ms | ~1.9× | 146 MB | 7 MB |
| JPEG 4096 | 260 ms | 96 ms | ~2.7× | 100 MB | 33 MB |
| PNG 4096 | 340 ms | 89 ms | ~3.8× | 464 MB | 30 MB |
| WEBP 4096 | 643 ms | 250 ms | ~2.6× | 592 MB | 147 MB |

Агрегат по `concurrency=1`, размеры ≥1024 (все форматы):

- latency p95: Pillow ~588 ms → pyvips ~231 ms (**~2.5× быстрее**)
- mean RSS delta: Pillow ~164 MB → pyvips ~28 MB (**~6× меньше прирост**)
- mean RSS peak: Pillow ~252 MB → pyvips ~116 MB

На concurrency 2–4 разрыв по памяти ещё заметнее (Pillow PNG/WEBP 4096×4 уходит к ~1.9–2.5 GB peak; pyvips остаётся сотнями MB). На мелких JPEG 512 px разница по latency невелика; выигрыш растёт с разрешением и с альфой/WEBP.

## Методика

```bash
# deps
uv sync --group imaging --group test
# Windows: winget install libvips.libvips  (bin должен быть в PATH)
# Linux:   apt install libvips42

uv run --group imaging --group test python tests/load/bench/image_preparation.py
# опционально: BENCH_OUT=tests/load/bench/out/image_preparation.json
```

Метрики на точку матрицы `(backend × format × size × concurrency)`:

- latency batch (`asyncio.gather` на N одновременных `prepare`)
- RSS delta / peak процесса (плотный sampling, видит native heap)
- tracemalloc peak (только Python heap — для libvips почти бесполезен)

Фикстуры синтетические (градиент + рамка). Это fair comparison pipeline, не качество OCR.

## Операционные следствия

| | Pillow | pyvips |
|---|---|---|
| Python dep | `pillow` в group `imaging` | `pyvips` в group `imaging` |
| System dep | нет | **libvips** обязателен в runtime image / dev machine |
| Память | полный decode в RAM | streaming / demand-driven pipeline |
| Сложность | проще API | нужен аккуратный strip metadata / ICC |

Docker/CI: при подключении imaging-group в образ добавить пакет libvips (`libvips42` / аналог) рядом с уже существующим `libmagic`.

## Когда пересмотреть

Перезапустить bench и обновить эту страницу, если:

- меняется контракт preparation (resize, другие codecs, ICC policy);
- целевой runtime — Linux worker с другой версией libvips;
- появляется GPU/другой preprocess path до OCR.

Сырой прогон: `tests/load/bench/out/` (локально, не в git).
