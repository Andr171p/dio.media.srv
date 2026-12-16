CORE_QUEUE = "media.core"  # Workflows и короткие persistence Activities
STORAGE_QUEUE = "media.storage"  # Multipart completion, storage cleanup
SECURITY_QUEUE = "media.security"  # Сканирование недоверенного содержимого
PROCESSING_TASK_QUEUE = "media.processing"  # Операции с загруженными Assets
TRANSCRIPTION_TASK_QUEUE = "media.transcription"  # Расшифровка аудио

OCR_LOCAL_TASK_QUEUE = "media.ocr.local"  # CPU-bound OCR через ONNX
OCR_CLOUD_TASK_QUEUE = "media.ocr.cloud"  # I/O-bound OCR через Yandex
VISION_TASK_QUEUE = "media.vision"  # Анализ изображений через AI Tunnel
