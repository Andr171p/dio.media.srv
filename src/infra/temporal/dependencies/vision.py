import asyncio
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.images.preparation import ImagePreparer
from src.application.processing.progress import ThrottledProgressReporter
from src.application.vision.analyzer import ImageAnalyzer
from src.infra.brokers import rabbit_publisher_scope
from src.infra.database.connection import create_database
from src.infra.images.preparation.vips import PyVipsConfig, PyVipsImagePreparer
from src.infra.providers.aitunnel import AiTunnelConfig, AiTunnelImageAnalyzer

from .inference import log_inference_usage, make_inference_scope
from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class VisionDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    analyzer: ImageAnalyzer
    image_preparer: ImagePreparer
    storage: S3Client
    progress: ThrottledProgressReporter
    _exit_stack: AsyncExitStack

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[VisionDeps]("vision_worker_deps")
get_vision_deps: Callable[[], VisionDeps] = runtime.get
session_factory = make_session_factory(get_vision_deps)
inference_scope = make_inference_scope(session_factory, publish_usage=log_inference_usage)


async def build_vision_deps() -> VisionDeps:
    stack = AsyncExitStack()

    try:
        engine, sessionmaker = create_database(PostgresConfig())
        stack.push_async_callback(engine.dispose)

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

        publisher = await stack.enter_async_context(rabbit_publisher_scope(persist=False))

        return VisionDeps(
            sessionmaker=sessionmaker,
            analyzer=analyzer,
            image_preparer=PyVipsImagePreparer(config, executor=executor),
            storage=storage,
            progress=ThrottledProgressReporter(publisher),
            _exit_stack=stack,
        )
    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def vision_deps_scope() -> AsyncIterator[VisionDeps]:
    async with runtime.scope(build_vision_deps) as deps:
        yield deps


__all__ = [
    "VisionDeps",
    "build_vision_deps",
    "get_vision_deps",
    "inference_scope",
    "session_factory",
    "vision_deps_scope",
]
