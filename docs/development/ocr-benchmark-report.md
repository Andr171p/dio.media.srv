# OCR Benchmark Report (dios-ocr-v1)

Синтетический корпоративный датасет (1С-подобные формы, browser errors, таблицы, код, документы).
Без клиентских/персональных данных.

- Generated at: `2026-12-13T10:37:14Z`
- Samples: **32**
- Models: RapidOCR PP-OCRv5 det + eslav rec + **PP-OCRv5 server cls** (`RAPID_OCR_MODEL_DIR=.models/rapidocr`)
- Yandex: live API (`YANDEX_OCR_*` ← `SPEECHKIT_API_KEY` / `SPEECHKIT_FOLDER_ID`)

## RapidOCR: v4 cls → v5 server cls

| Metric | v4 cls (prev) | v5 server cls (now) | Δ |
|---|---:|---:|---|
| CER mean | 0.3646 | **0.3594** | −0.005 |
| WER mean | 0.4439 | 0.4539 | +0.010 |
| Identifier recall | 0.5625 | 0.5625 | 0 |
| Latency p50 ms | 997 | 1217 | +220 |
| Failed | 0 | 0 | 0 |
| `1c-interface` CER | 0.7727 | **0.7519** | −0.021 |

Качество почти на уровне предыдущего прогона (чуть лучше CER / 1C); latency выше из‑за server cls (~6.5 MiB). Identifier recall не изменился.

## rapidocr

- CER mean: **0.3594**
- WER mean: **0.4539**
- Exact identifier recall: **0.5625**
- Latency p50 ms: **1216.8**
- Failed: **0**
- Empty false positive rate: **0.0000**

### By category

- `1c-interface` (n=8): CER=0.7519, WER=0.8450, id_recall=0.9375
- `browser-error` (n=6): CER=0.2575, WER=0.2778, id_recall=0.5000
- `code-screen` (n=4): CER=0.0160, WER=0.1176, id_recall=0.0000
- `table` (n=4): CER=0.1795, WER=0.5000, id_recall=0.7500
- `document` (n=4): CER=0.1329, WER=0.2400, id_recall=0.0000
- `no-text` (n=3): CER=0.0000, WER=0.0000, id_recall=1.0000
- `rotated` (n=3): CER=0.8755, WER=0.8889, id_recall=0.5000

## yandex_cloud

- CER mean: **0.2944**
- WER mean: **0.2843**
- Exact identifier recall: **0.8621**
- Latency p50 ms: **990.3**
- Failed: **3**
- Empty false positive rate: **0.0000**

### By category

- `1c-interface` (n=8): CER=0.7720, WER=0.8000, id_recall=1.0000
- `browser-error` (n=6): CER=0.2335, WER=0.1111, id_recall=0.5000
- `code-screen` (n=4): CER=0.0000, WER=0.0000, id_recall=1.0000
- `table` (n=4): CER=0.1603, WER=0.2143, id_recall=0.7500
- `document` (n=4): CER=0.0795, WER=0.0800, id_recall=1.0000
- `no-text` (n=3): CER=0.0000, WER=0.0000, id_recall=1.0000

## Выводы

1. Yandex по-прежнему сильнее по identifier recall (**0.86** vs **0.56**).
2. v5 server cls даёт небольшой выигрыш по CER / 1C, без роста identifier recall; p50 latency +~220 ms.
3. Yandex failed=3 — rotated samples (geometry contract).
4. Для FAST разумнее mobile cls, если latency важнее микровыигрыша CER.

## Модели RapidOCR (локально)

```bash
mkdir -p .models/rapidocr
curl -L -o .models/rapidocr/det.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx"
curl -L -o .models/rapidocr/cls.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/cls/ch_PP-LCNet_x1_0_textline_ori_cls_server.onnx"
curl -L -o .models/rapidocr/rec.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/eslav_PP-OCRv5_rec_mobile.onnx"
export RAPID_OCR_MODEL_DIR="$PWD/.models/rapidocr"
```

## Как воспроизвести

```bash
uv sync --group test --group onnx --group ocr
uv run python -m tests.benchmarks.ocr.generate_dataset
export YANDEX_OCR_API_KEY="$SPEECHKIT_API_KEY"
export YANDEX_OCR_FOLDER_ID="$SPEECHKIT_FOLDER_ID"
export RAPID_OCR_MODEL_DIR="$PWD/.models/rapidocr"
MEDIA_LIVE=1 uv run --group ocr python -m tests.benchmarks.ocr.runner \
  --providers rapidocr,yandex_cloud --write-docs
```
