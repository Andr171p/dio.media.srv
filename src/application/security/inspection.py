import asyncio
import threading
from contextlib import aclosing
from functools import lru_cache

import magic
from ddf.application.storage import ObjectStorage

from src.domain.assets import BlobRef

_thread_lock = threading.Lock()

_MAX_PREFIX_BYTES = 64 * 1024


@lru_cache(maxsize=1)
def _get_detector() -> magic.Magic:
    """Возвращает инициализированный экземпляр ``Magic`` в режиме MIME."""
    return magic.Magic(mime=True)


def _inspect_buffer_sync(buffer: bytes) -> str:
    """Вызывает ``libmagic`` потокобезопасно для переданного буфера."""
    detector = _get_detector()
    with _thread_lock:
        return detector.from_buffer(buffer)


def _normalize_mime_type(raw_mime: str) -> str:
    """Нормализует MIME-строку вида ``type/subtype; charset=...`` до ``type/subtype``."""
    return raw_mime.split(";", maxsplit=1)[0].strip().lower()


async def _read_prefix(
    blob: BlobRef,
    *,
    storage: ObjectStorage,
    max_prefix_bytes: int = _MAX_PREFIX_BYTES,
) -> bytes:
    """Читает из хранилища префикс объекта длиной не более ``max_prefix_bytes``."""

    if max_prefix_bytes <= 0:
        return b""

    chunks: list[bytes] = []
    remaining = max_prefix_bytes

    async with aclosing(
            storage.download_stream(
                blob.key,
                chunk_size=min(max_prefix_bytes, _MAX_PREFIX_BYTES),
                version_id=blob.version_id,
            )
    ) as stream:
        async for chunk in stream:
            if not chunk:
                continue

            view = memoryview(chunk)
            part = bytes(view[:remaining])
            chunks.append(part)
            remaining -= len(part)

            if remaining <= 0:
                break

    return b"".join(chunks)


async def detect_content_type(
    blob: BlobRef,
    *,
    storage: ObjectStorage,
    max_prefix_bytes: int = _MAX_PREFIX_BYTES,
) -> str:
    """Определяет MIME-тип объекта по его начальному префиксу через ``libmagic``.

    Результат является технической классификацией содержимого и не заменяет
    проверку безопасности или глубокий анализ формата на этапе обработки.
    """

    if not (prefix := await _read_prefix(blob, storage=storage, max_prefix_bytes=max_prefix_bytes)):
        return "application/octet-stream"

    raw_mime = await asyncio.to_thread(_inspect_buffer_sync, prefix)
    return _normalize_mime_type(raw_mime) or "application/octet-stream"


__all__ = ["detect_content_type"]
