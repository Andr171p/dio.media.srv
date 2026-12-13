import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ocr.publication import PublicationTransaction
from src.application.ocr.recognizer import OcrRecognizer
from src.infra.imaging.vips import PyVipsConfig, PyVipsImagePreparer

from .inference import log_inference_usage, make_inference_scope
from .processing import ProcessingDeps, build_processing_deps
from .runtime import WorkerRuntime
from .session import make_session_factory

logger = logging.getLogger(__name__)

s3_config = S3Config()  # type: ignore[call-arg]
storage = s3_client = S3Client(s3_config)


pyvips_config = PyVipsConfig()
image_executor = ThreadPoolExecutor(
    max_workers=pyvips_config.max_concurrent_preparations,
    thread_name_prefix="media-imaging",
)
image_preparer = pyvips_image_preparer = PyVipsImagePreparer(pyvips_config, executor=image_executor)


async def _build_recognizers(stack: AsyncExitStack) -> Mapping[str, OcrRecognizer]:
    from src.infra.ocr.rapidocr import RapidOcrConfig, RapidOcrRecognizer
    from src.infra.yandex_cloud.ocr import YandexOcrConfig
    from src.infra.yandex_cloud.ocr.sync import YandexOcrRecognizer

    recognizers: dict[str, OcrRecognizer] = {}

    rapidocr_config = RapidOcrConfig()

    if rapidocr_config.detection_model_path.is_file() and rapidocr_config.recognition_model_path.is_file():
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rapidocr")
        stack.push_async_callback(asyncio.to_thread, executor.shutdown, wait=True, cancel_futures=True)
        recognizers["rapidocr"] = await asyncio.to_thread(RapidOcrRecognizer, rapidocr_config, executor=executor)
    else:
        logger.warning("RapidOCR models not found under %s; local OCR provider disabled", rapidocr_config.model_dir)

    yandex_ocr_config = YandexOcrConfig()  # type: ignore[call-arg]
    recognizers["yandex_cloud"] = YandexOcrRecognizer(yandex_ocr_config)

    return recognizers


@dataclass(frozen=True, slots=True)
class OcrDeps:
    processing: ProcessingDeps
    recognizers: Mapping[str, OcrRecognizer]
    _exit_stack: AsyncExitStack

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self.processing.sessionmaker

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[OcrDeps]("ocr_worker_deps")
get_ocr_deps: Callable[[], OcrDeps] = runtime.get
session_factory = make_session_factory(get_ocr_deps)

inference_scope = make_inference_scope(session_factory, publish_usage=log_inference_usage)


@asynccontextmanager
async def publication_scope() -> AsyncIterator[PublicationTransaction]:
    deps = get_ocr_deps()

    async with session_factory() as session:
        yield PublicationTransaction(
            asset_repository=deps.processing.asset_repository(session),
            job_repository=deps.processing.job_repository(session),
            outbox=deps.processing.outbox(session),
            uow=session,
        )


async def build_ocr_deps() -> OcrDeps:
    stack = AsyncExitStack()

    try:
        processing = await build_processing_deps()
        stack.push_async_callback(processing.close)

        stack.push_async_callback(storage.close)
        stack.push_async_callback(asyncio.to_thread, image_executor.shutdown, wait=True, cancel_futures=True)

        return OcrDeps(
            processing=processing,
            recognizers=await _build_recognizers(stack),
            _exit_stack=stack,
        )

    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def ocr_deps_scope() -> AsyncIterator[OcrDeps]:
    async with runtime.scope(build_ocr_deps) as deps:
        yield deps


__all__ = [
    "get_ocr_deps",
    "image_preparer",
    "inference_scope",
    "ocr_deps_scope",
    "publication_scope",
    "session_factory",
    "storage",
]
