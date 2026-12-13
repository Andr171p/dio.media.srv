# Benchmarks

Сравнение **реальных** моделей/профилей: latency, качество (WER/субъективно), стоимость. Платные. Не входят в default CI.

- Transcription: runner skeleton (нужны golden audio + ключи).
- OCR: [tests/benchmarks/ocr/README.md](ocr/README.md) — синтетический `dios-ocr-v1`, CER/WER/identifier recall.

Не смешивать с load (load меряет Media + simulator).
