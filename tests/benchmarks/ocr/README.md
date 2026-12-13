# OCR quality / performance benchmarks

Сравнивает RapidOCR (FAST) и Yandex OCR (ACCURACY) на синтетическом датасете `dios-ocr-v1`.

## Датасет

```bash
uv run python -m tests.benchmarks.ocr.generate_dataset
```

32 PNG: 1C-like forms, browser errors, code, tables, documents, empty, rotated.  
Ground truth + exact identifiers. Без реальных клиентских скринов.

## Модели RapidOCR

```bash
mkdir -p .models/rapidocr
curl -L -o .models/rapidocr/det.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx"
# PP-OCRv5 server cls (textline orientation)
curl -L -o .models/rapidocr/cls.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/cls/ch_PP-LCNet_x1_0_textline_ori_cls_server.onnx"
curl -L -o .models/rapidocr/rec.onnx \
  "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/eslav_PP-OCRv5_rec_mobile.onnx"
export RAPID_OCR_MODEL_DIR="$PWD/.models/rapidocr"
```

## Запуск

```bash
# RapidOCR (нужны ONNX в RAPID_OCR_MODEL_DIR)
uv run --group ocr python -m tests.benchmarks.ocr.runner --providers rapidocr --write-docs

# Yandex (платно; можно взять SPEECHKIT_API_KEY/FOLDER_ID → YANDEX_OCR_*)
MEDIA_LIVE=1 uv run python -m tests.benchmarks.ocr.runner --providers yandex_cloud --write-docs

# Оба
MEDIA_LIVE=1 uv run --group ocr python -m tests.benchmarks.ocr.runner \
  --providers rapidocr,yandex_cloud --write-docs
```

Отчёт: [docs/development/ocr-benchmark-report.md](../../../docs/development/ocr-benchmark-report.md).

## Метрики

CER, WER, exact identifier recall, empty false positive rate, latency p50.
