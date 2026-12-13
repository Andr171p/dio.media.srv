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
- [ ] Workflow replay histories (записать с stage/prod прогонов)
- [ ] Transcription regression после merge
- [ ] E2E OCR (`tests/e2e/processing/test_ocr.py`) на compose stack
- [ ] Recovery / cancellation E2E

## Production readiness

- [ ] RapidOCR vs Yandex benchmarks + отчёт в docs
- [ ] Load tests (system на simulator / inference на RapidOCR)
- [ ] Cloud rotation verification
- [ ] Unknown inference reconciliation policy
- [ ] Workspace retention and cleanup policy
- [ ] Observability (metrics/logs для OCR queues)
- [ ] Stage deployment smoke

## CI notes

Default PR CI: unit + integration, без платных провайдеров.  
Yandex OCR в CI — через `tests/support/provider_simulator/ocr.py`.  
Real RapidOCR ONNX — только при наличии моделей / отдельный job.
