# OCR quality / performance benchmarks

Сравнивает RapidOCR (FAST) и Yandex OCR (ACCURACY) на обезличенном датасете.

## Структура (целевая)

```text
benchmarks/ocr/
  datasets/dios-ocr-v1/
    manifest.jsonl
    images/
    ground_truth/
  runner.py
  metrics.py
  reports/
```

## Метрики

- CER / WER
- Exact identifier match (коды ошибок, номера)
- Detection recall / polygon IoU
- Empty false positive rate
- Latency p50/p95, images/min, peak RSS
- Estimated cost from usage × tariff (вне Media app)

## Запуск

Пока runner общий `tests/benchmarks/runner.py` — заглушка.  
Платные Yandex-запросы только с выделенным budget и `MEDIA_LIVE=1`.

Результаты сохранять в `docs/development/` как артефакт сравнения перед закреплением FAST/ACCURACY.
