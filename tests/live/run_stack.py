"""Поднимает Media (API, workers, relay) с реальными провайдерами для ручных прогонов.

Тот же ``ManagedStack``, что и в live-тестах: тестовая авторизация по токену, ключи провайдеров
из ``.env``, логи процессов в ``tests/e2e/.logs``. Работает, пока не нажат Ctrl+C.

Запуск (нужен ``docker compose up -d postgres rustfs temporal``)::

    uv run --group test --group onnx --group imaging --group ocr --group video python -m tests.live.run_stack

Клиент для анализа видео: ``tests/live/analyze_video.py``.
"""

from __future__ import annotations

import logging
import os
import sys
import time

from tests.e2e.harness.env import apply_e2e_env
from tests.e2e.harness.stack import DEFAULT_HOST, DEFAULT_PORT, LOG_DIR, ManagedStack, infra_available

log = logging.getLogger("media.stack")

NAMESPACE = "live"
REQUIRED_CREDENTIALS = ("AITUNNEL_API_KEY", "SPEECHKIT_API_KEY", "SPEECHKIT_FOLDER_ID")
# Записи встреч весят сотни мегабайт; E2E-окружение по умолчанию ограничивает исходник 16 MiB.
MAX_SOURCE_BYTES = 8 * 1024**3
# На экранах с плотным текстом RapidOCR в один поток тратит 30–90 с на кадр, и пачка OCR не укладывается
# в 15-минутный таймаут activity. Четыре потока ускоряют кадр в 2–3 раза.
RAPID_OCR_THREADS = 4
HEALTH_INTERVAL_S = 5.0


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", force=True)
    log.disabled = False


def _configure_env() -> None:
    os.environ.setdefault("PROCESSING_MAX_SOURCE_SIZE_BYTES", str(MAX_SOURCE_BYTES))
    apply_e2e_env(providers="live")
    os.environ.setdefault("RAPID_OCR_INTRA_OP_NUM_THREADS", str(RAPID_OCR_THREADS))
    log.info("RapidOCR: %s потока ONNX Runtime", os.environ["RAPID_OCR_INTRA_OP_NUM_THREADS"])
    if not (os.getenv("YANDEX_OCR_API_KEY") and os.getenv("YANDEX_OCR_FOLDER_ID")):
        log.warning("YANDEX_OCR_* не заданы: ocr-cloud не запускается, OCR в режиме accuracy недоступен")
        os.environ.setdefault("MEDIA_E2E_OCR_CLOUD_REPLICAS", "0")


def _watch(stack: ManagedStack) -> None:
    alive = {name for name, _ in stack.processes_named("")}
    while True:
        time.sleep(HEALTH_INTERVAL_S)
        current = {name for name, _ in stack.processes_named("")}
        for name in sorted(alive - current):
            log.error("Процесс %s завершился, см. %s", name, LOG_DIR / name)
        alive = current


def main() -> int:
    _configure_logging()
    _configure_env()

    missing = [name for name in REQUIRED_CREDENTIALS if not os.getenv(name)]
    if missing:
        log.error("Нет ключей провайдеров в .env: %s", ", ".join(missing))
        return 2
    if not infra_available():
        log.error("Compose-инфраструктура недоступна. Запустите: docker compose up -d postgres rustfs temporal")
        return 2

    stack = ManagedStack(base_url=f"http://{DEFAULT_HOST}:{DEFAULT_PORT}", namespace=NAMESPACE, providers="live")
    try:
        log.info("Запуск API, workers и relay (логи: %s)", LOG_DIR)
        stack.start()
        # fileConfig из migrations/env.py отключает уже созданные логгеры и поднимает уровень root.
        _configure_logging()
        processes = ", ".join(name.removesuffix(".log") for name, _ in stack.processes_named(""))
        log.info("Media готов: %s", stack.base_url)
        log.info("Процессы: %s", processes)
        log.info("Токен: %s, namespace: %s", stack.token, stack.namespace)
        log.info("Анализ видео: python tests/live/analyze_video.py <путь к видео>. Остановка: Ctrl+C")
        _watch(stack)
    except KeyboardInterrupt:
        log.info("Остановка по Ctrl+C")
    finally:
        stack.stop()
        log.info("Media остановлен")
    return 0


if __name__ == "__main__":
    sys.exit(main())
