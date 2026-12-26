# Документация DIOS Media Service

- [Обзор архитектуры](architecture/overview.md)
- [Локальное окружение](development/environment.md) — compose-стек и запуск API / workers
- [Стандарты тестирования](development/testing.md) — уровни, структура, style, запуск
- [Публичные события](development/public-events-test-plan.md) — RabbitMQ lifecycle events и тест-план
- [Provider Simulator](development/provider-simulator.md) — virtualization AI Tunnel / SpeechKit для e2e и load
- [Image preparation: Pillow vs pyvips](development/image-preparation.md) — выбор backend для OCR preprocess
- [Adding processing operations](development/adding-processing-operations.md) — guide для Vision/OCR-подобных операций
- [OCR release checklist](development/ocr-release-checklist.md) — DoD закрытия OCR
- [OCR benchmark report](development/ocr-benchmark-report.md) — RapidOCR vs Yandex на dios-ocr-v1
- [Vision — бенчмарк и нагрузка](development/vision-benchmark-report.md) — качество моделей на AI Tunnel и производительность Media с симулятором
- [Video analysis — результаты тестирования](development/video-analysis-test-report.md) — что проверено, итоги E2E / live / нагрузки, открытые вопросы и команды запуска
- [Frame extraction](development/frame-extraction.md) — извлечение кадров видео по timestamps
