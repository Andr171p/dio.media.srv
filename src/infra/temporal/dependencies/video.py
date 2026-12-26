import asyncio
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ddf.infra.s3 import S3Client
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.audio.synchronization import SynchronizedAudioExtractor
from src.application.frame_extraction.config import FrameExtractionConfig
from src.application.video.decoder import VideoDecoder
from src.application.video.frame_extractor import VideoFrameExtractor
from src.application.video.probe import VideoProber
from src.application.video_analysis.config import VideoAnalysisConfig
from src.infra.ffmpeg import MediaToolsConfig
from src.infra.ffmpeg.audio import FFmpegAudioProcessor
from src.infra.ffmpeg.video import FFprobeVideoProber
from src.infra.temporal.config import VideoWorkerConfig
from src.infra.video.decoders.av import PyAvConfig, PyAvVideoDecoder

from .processing import ProcessingDeps, build_processing_deps
from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class VideoDeps:
    processing: ProcessingDeps
    prober: VideoProber
    decoder: VideoDecoder
    frame_extractor: VideoFrameExtractor
    audio_extractor: SynchronizedAudioExtractor
    config: VideoAnalysisConfig
    extraction_config: FrameExtractionConfig
    executor: ThreadPoolExecutor
    semaphore: asyncio.Semaphore
    _exit_stack: AsyncExitStack

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self.processing.sessionmaker

    @property
    def storage(self) -> S3Client:
        return self.processing.storage

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[VideoDeps]("video_worker_deps")
get_video_deps: Callable[[], VideoDeps] = runtime.get
session_factory = make_session_factory(get_video_deps)


async def build_video_deps(*, worker_config: VideoWorkerConfig) -> VideoDeps:
    stack = AsyncExitStack()

    try:
        processing = await build_processing_deps()
        stack.push_async_callback(processing.close)

        media_tools_config = MediaToolsConfig()
        prober = FFprobeVideoProber(media_tools_config)
        audio_extractor = FFmpegAudioProcessor(media_tools_config)

        pyav_config = PyAvConfig()
        decoder = PyAvVideoDecoder(pyav_config)

        executor = ThreadPoolExecutor(
            max_workers=worker_config.max_concurrent_preparations,
            thread_name_prefix="media-video",
        )
        stack.push_async_callback(asyncio.to_thread, executor.shutdown, wait=True, cancel_futures=True)

        return VideoDeps(
            processing=processing,
            prober=prober,
            decoder=decoder,
            frame_extractor=decoder,
            audio_extractor=audio_extractor,
            config=processing.video_config,
            extraction_config=FrameExtractionConfig(),
            executor=executor,
            semaphore=asyncio.Semaphore(worker_config.max_concurrent_preparations),
            _exit_stack=stack,
        )
    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def video_deps_scope(*, worker_config: VideoWorkerConfig) -> AsyncIterator[VideoDeps]:
    async with runtime.scope(partial(build_video_deps, worker_config=worker_config)) as deps:
        yield deps


__all__ = ["VideoDeps", "build_video_deps", "get_video_deps", "session_factory", "video_deps_scope"]
