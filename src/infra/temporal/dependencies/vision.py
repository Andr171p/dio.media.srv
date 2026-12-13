import asyncio
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.vision.analyzer import ImageAnalyzer
from src.application.vision.commands import ImagePreparer
from src.application.vision.publication import PublicationTransaction
from src.infra.aitunnel import AiTunnelConfig, AiTunnelImageAnalyzer
from src.infra.imaging.vips import PyVipsConfig, PyVipsImagePreparer

from .inference import log_inference_usage, make_inference_scope
from .processing import ProcessingDeps, build_processing_deps
from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class VisionDeps:
    processing: ProcessingDeps
    analyzer: ImageAnalyzer
    image_preparer: ImagePreparer
    storage: S3Client
    max_source_bytes: int
    _exit_stack: AsyncExitStack

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self.processing.sessionmaker

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[VisionDeps]("vision_worker_deps")
get_vision_deps: Callable[[], VisionDeps] = runtime.get
session_factory = make_session_factory(get_vision_deps)
inference_scope = make_inference_scope(session_factory, publish_usage=log_inference_usage)


@asynccontextmanager
async def publication_scope() -> AsyncIterator[PublicationTransaction]:
    processing = get_vision_deps().processing

    async with session_factory() as session:
        yield PublicationTransaction(
            asset_repository=processing.asset_repository(session),
            job_repository=processing.job_repository(session),
            outbox=processing.outbox(session),
            uow=session,
        )


async def build_vision_deps() -> VisionDeps:
    stack = AsyncExitStack()

    try:
        processing = await build_processing_deps()
        stack.push_async_callback(processing.close)

        storage = S3Client(S3Config())
        stack.push_async_callback(storage.close)

        config = PyVipsConfig()
        executor = ThreadPoolExecutor(
            max_workers=config.max_concurrent_preparations,
            thread_name_prefix="media-imaging",
        )
        stack.push_async_callback(asyncio.to_thread, executor.shutdown, wait=True, cancel_futures=True)

        analyzer = AiTunnelImageAnalyzer(AiTunnelConfig())  # type: ignore[call-arg]
        stack.push_async_callback(analyzer.close)

        return VisionDeps(
            processing=processing,
            analyzer=analyzer,
            image_preparer=PyVipsImagePreparer(config, executor=executor),
            storage=storage,
            max_source_bytes=min(
                processing.config.max_source_size_bytes or config.max_input_bytes,
                config.max_input_bytes,
            ),
            _exit_stack=stack,
        )
    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def vision_deps_scope() -> AsyncIterator[VisionDeps]:
    async with runtime.scope(build_vision_deps) as deps:
        yield deps
