# OCR Release Checklist

## Implementation

- [x] OCR application contracts
- [x] PyVipsImagePreparer
- [x] RapidOCR recognizer
- [x] Yandex OCR recognizer
- [x] Generic Inference Foundation
- [x] Inference unit tests
- [x] OCR application integration (FakeOcrRecognizer)
- [x] Publication
- [x] Temporal workflow
- [x] Worker registration (`ocr-local` / `ocr-cloud`)
- [x] API operation registry

## Verification

- [x] OCR unit tests (`tests/unit/application/ocr`)
- [x] Imaging preparation tests (`tests/unit/imaging`)
- [x] Provider contract tests (`tests/contracts/ocr`)
- [x] Yandex adapter + HTTP simulator
- [x] RapidOCR mapping unit tests
- [x] Application integration INT-сценарии
- [x] Workflow tests (`tests/integration/temporal/test_ocr_workflow.py`)
- [x] Workflow replay histories (`tests/resources/temporal/histories/ocr/`)
- [ ] Transcription regression после merge
- [x] E2E OCR сценарии написаны (`test_ocr.py`, `test_ocr_recovery.py`)
- [ ] E2E OCR прогон на compose stack
- [x] Live smoke/rotation тесты написаны (`tests/live/test_yandex_ocr_smoke.py`)
- [ ] Live smoke прогон с `MEDIA_LIVE=1`

## Production readiness

- [x] Synthetic dataset + benchmark runner/metrics + docs scaffold
- [ ] RapidOCR vs Yandex live benchmark numbers в отчёте
- [x] Load harness: `processing-ocr.js` + `ocr_inference.py`
- [ ] Load baseline прогон + критерии
- [ ] Cloud rotation verification (live)
- [ ] Unknown inference reconciliation policy
- [ ] Workspace retention and cleanup policy
- [ ] Observability (metrics/logs для OCR queues)
- [ ] Stage deployment smoke

## CI notes

Default PR CI: unit + integration, без платных провайдеров.  
Yandex OCR в CI — через `tests/support/provider_simulator/ocr.py`.  
Real RapidOCR ONNX — только при наличии моделей / отдельный job.
