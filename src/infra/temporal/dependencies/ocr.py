from typing import Literal

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.images.preparation import ImagePreparer
from src.application.ocr.recognizer import OcrRecognizer
from src.application.processing.progress import ThrottledProgressReporter
from src.infra.brokers import rabbit_publisher_scope
from src.infra.database.connection import create_database
from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer

from .inference import log_inference_usage, make_inference_scope
from .runtime import WorkerRuntime
from .session import make_session_factory

logger = logging.getLogger(__name__)

type OcrWorkerMode = Literal["local", "cloud", "all"]


async def _build_recognizers(stack: AsyncExitStack, *, mode: OcrWorkerMode) -> Mapping[str, OcrRecognizer]:
    recognizers: dict[str, OcrRecognizer] = {}

    if mode in {"local", "all"}:
        from src.infra.providers.rapidocr import RapidOcrConfig, RapidOcrRecognizer

        rapidocr_config = RapidOcrConfig()
        if rapidocr_config.detection_model_path.is_file() and rapidocr_config.recognition_model_path.is_file():
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rapidocr")
            stack.push_async_callback(asyncio.to_thread, executor.shutdown, wait=True, cancel_futures=True)
            recognizers["rapidocr"] = await asyncio.to_thread(RapidOcrRecognizer, rapidocr_config, executor=executor)
        else:
            logger.warning("RapidOCR models not found under %s; local OCR provider disabled", rapidocr_config.model_dir)

    if mode in {"cloud", "all"}:
        from src.infra.providers.yandex_cloud.ocr import YandexOcrConfig
        from src.infra.providers.yandex_cloud.ocr.sync import YandexOcrRecognizer

        yandex_ocr_config = YandexOcrConfig()  # type: ignore[call-arg]
        recognizers["yandex_cloud"] = YandexOcrRecognizer(yandex_ocr_config)

    return recognizers


@dataclass(frozen=True, slots=True)
class OcrDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    storage: S3Client
    image_preparer: ImagePreparer
    recognizers: Mapping[str, OcrRecognizer]
    progress: ThrottledProgressReporter
    _exit_stack: AsyncExitStack

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[OcrDeps]("ocr_worker_deps")
get_ocr_deps: Callable[[], OcrDeps] = runtime.get
session_factory = make_session_factory(get_ocr_deps)
inference_scope = make_inference_scope(session_factory, publish_usage=log_inference_usage)


async def build_ocr_deps(*, mode: OcrWorkerMode = "all") -> OcrDeps:
    stack = AsyncExitStack()

    try:
        engine, sessionmaker = create_database(PostgresConfig())
        stack.push_async_callback(engine.dispose)

        storage = S3Client(S3Config())
        stack.push_async_callback(storage.close)

        pyvips_config = PyVipsConfig()
        image_executor = ThreadPoolExecutor(
            max_workers=pyvips_config.max_concurrent_preparations,
            thread_name_prefix="media-imaging",
        )
        stack.push_async_callback(asyncio.to_thread, image_executor.shutdown, wait=True, cancel_futures=True)
        image_preparer = PyVipsImagePreparer(pyvips_config, executor=image_executor)

        publisher = await stack.enter_async_context(rabbit_publisher_scope(persist=False))

        return OcrDeps(
            sessionmaker=sessionmaker,
            storage=storage,
            image_preparer=image_preparer,
            recognizers=await _build_recognizers(stack, mode=mode),
            progress=ThrottledProgressReporter(publisher),
            _exit_stack=stack,
        )

    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def ocr_deps_scope(*, mode: OcrWorkerMode = "all") -> AsyncIterator[OcrDeps]:
    async with runtime.scope(partial(build_ocr_deps, mode=mode)) as deps:
        yield deps


__all__ = [
    "OcrDeps",
    "OcrWorkerMode",
    "build_ocr_deps",
    "get_ocr_deps",
    "inference_scope",
    "ocr_deps_scope",
    "session_factory",
]
