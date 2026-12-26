from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ddf.infra.database.sqlalchemy import PostgresConfig
from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.audio import AudioPreparationLimits, AudioProcessor, VoiceActivityDetector
from src.application.processing.progress import ThrottledProgressReporter
from src.application.transcription import AsyncSpeechRecognizer, SpeechRecognizer
from src.infra.brokers import rabbit_publisher_scope
from src.infra.database.connection import create_database
from src.infra.ffmpeg import MediaToolsConfig
from src.infra.ffmpeg.audio import FFmpegAudioProcessor
from src.infra.providers.aitunnel import AiTunnelConfig, AiTunnelSpeechRecognizer
from src.infra.providers.yandex_cloud.speechkit import SpeechKitConfig
from src.infra.providers.yandex_cloud.speechkit.asynchronous import SpeechKitAsyncSpeechRecognizer

from .inference import log_inference_usage, make_inference_scope
from .runtime import WorkerRuntime
from .session import make_session_factory


@dataclass(frozen=True, slots=True)
class TranscriptionDeps:
    sessionmaker: async_sessionmaker[AsyncSession]
    storage: S3Client
    audio_processor: AudioProcessor
    vad: VoiceActivityDetector
    limits: AudioPreparationLimits
    direct_recognizers: Mapping[str, SpeechRecognizer]
    async_recognizers: Mapping[str, AsyncSpeechRecognizer]
    progress: ThrottledProgressReporter
    _exit_stack: AsyncExitStack

    async def close(self) -> None:
        await self._exit_stack.aclose()


runtime = WorkerRuntime[TranscriptionDeps]("transcription_worker_deps")
get_transcription_deps: Callable[[], TranscriptionDeps] = runtime.get
session_factory = make_session_factory(get_transcription_deps)
inference_scope = make_inference_scope(session_factory, publish_usage=log_inference_usage)


async def build_transcription_deps(*, limits: AudioPreparationLimits) -> TranscriptionDeps:
    stack = AsyncExitStack()

    try:
        engine, sessionmaker = create_database(PostgresConfig())
        stack.push_async_callback(engine.dispose)

        storage = S3Client(S3Config())
        stack.push_async_callback(storage.close)

        audio_processor = FFmpegAudioProcessor(MediaToolsConfig())

        aitunnel_recognizer = AiTunnelSpeechRecognizer(AiTunnelConfig())  # type: ignore[call-arg]
        stack.push_async_callback(aitunnel_recognizer.close)

        speechkit_recognizer = SpeechKitAsyncSpeechRecognizer(SpeechKitConfig())  # type: ignore[call-arg]
        stack.push_async_callback(speechkit_recognizer.close)

        from src.infra.vad.silero import SileroVoiceActivityDetector, get_silero_vad

        vad = SileroVoiceActivityDetector()
        if type(vad).__name__ == "SileroVoiceActivityDetector":
            get_silero_vad()

        publisher = await stack.enter_async_context(rabbit_publisher_scope(persist=False))

        return TranscriptionDeps(
            sessionmaker=sessionmaker,
            storage=storage,
            audio_processor=audio_processor,
            vad=vad,
            limits=limits,
            direct_recognizers={"aitunnel": aitunnel_recognizer},
            async_recognizers={"yandex_cloud": speechkit_recognizer},
            progress=ThrottledProgressReporter(publisher),
            _exit_stack=stack,
        )

    except BaseException:
        await stack.aclose()
        raise


@asynccontextmanager
async def transcription_deps_scope(*, limits: AudioPreparationLimits) -> AsyncIterator[TranscriptionDeps]:
    async with runtime.scope(partial(build_transcription_deps, limits=limits)) as deps:
        yield deps


__all__ = [
    "TranscriptionDeps",
    "build_transcription_deps",
    "get_transcription_deps",
    "inference_scope",
    "session_factory",
    "transcription_deps_scope",
]
