import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial

from ddf.infra.s3 import S3Client, S3Config
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.audio import AudioPreparationLimits, VoiceActivityDetector
from src.application.inference import InferenceCallRepository, InferenceUsageUpdated
from src.application.inference.scopes import InferenceTransaction, UsagePublisher
from src.application.transcription import AsyncSpeechRecognizer, SpeechRecognizer
from src.application.transcription.publication import PublicationTransaction
from src.infra.aitunnel import AiTunnelConfig, AiTunnelSpeechRecognizer
from src.infra.database.repositories import SqlAlchemyInferenceCallRepository
from src.infra.ffmpeg import FFmpegAudioProcessor, MediaToolsConfig
from src.infra.yandex_cloud.speechkit import SpeechKitConfig
from src.infra.yandex_cloud.speechkit.asynchronous import SpeechKitAsyncSpeechRecognizer

from .processing import ProcessingDeps, build_processing_deps
from .runtime import WorkerRuntime
from .session import make_session_factory

logger = logging.getLogger(__name__)

type UsagePublisherFactory = Callable[[AsyncSession], UsagePublisher]

# --- process-lifetime (module-level) ---

s3_config = S3Config()
storage = multipart_storage = s3_client = S3Client(s3_config)

media_tools_config = MediaToolsConfig()
audio_processor = ffmpeg_audio_processor = FFmpegAudioProcessor(media_tools_config)

aitunnel_config = AiTunnelConfig()  # type: ignore[call-arg]
aitunnel_speech_recognizer = AiTunnelSpeechRecognizer(aitunnel_config)

speechkit_config = SpeechKitConfig()  # type: ignore[call-arg]
speechkit_async_speech_recognizer = SpeechKitAsyncSpeechRecognizer(speechkit_config)

# Direct speech recognizers registry, format: [provider]: [provider_recognizer_iml]
direct_recognizers: dict[str, SpeechRecognizer] = {
    "aitunnel": aitunnel_speech_recognizer,
    # Register new provider recognizer here
}

# Async speech recognizers registry, format: [provider]: [provider_recognizer_iml]
async_recognizers: dict[str, AsyncSpeechRecognizer] = {
    "yandex_cloud": speechkit_async_speech_recognizer,
    # Register new provider recognizer here
}


async def log_inference_usage(event: InferenceUsageUpdated) -> None:
    logger.info(
        "Inference usage update requested",
        extra={"inference_call_id": str(event.call_id), "inference_revision": event.revision},
    )


@dataclass(frozen=True, slots=True)
class TranscriptionDeps:
    processing: ProcessingDeps

    vad: VoiceActivityDetector
    limits: AudioPreparationLimits

    _exit_stack: AsyncExitStack

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self.processing.sessionmaker

    # noinspection PyMethodMayBeStatic
    def inference_repository(self, session: AsyncSession) -> InferenceCallRepository:
        return SqlAlchemyInferenceCallRepository(session)

    async def close(self) -> None:
        await self._exit_stack.aclose()


# --- runtime wiring ---

runtime = WorkerRuntime[TranscriptionDeps]("transcription_worker_deps")
get_transcription_deps: Callable[[], TranscriptionDeps] = runtime.get
# Protocol attr vs field/@property — same runtime shape.
session_factory = make_session_factory(get_transcription_deps)  # type: ignore[arg-type]


@asynccontextmanager
async def inference_scope() -> AsyncIterator[InferenceTransaction]:
    deps = get_transcription_deps()

    async with session_factory() as session:
        yield InferenceTransaction(
            repository=deps.inference_repository(session),
            publish_usage=log_inference_usage,
            uow=session,
        )


@asynccontextmanager
async def publication_scope() -> AsyncIterator[PublicationTransaction]:
    deps = get_transcription_deps()

    async with session_factory() as session:
        yield PublicationTransaction(
            asset_repository=deps.processing.asset_repository(session),
            job_repository=deps.processing.job_repository(session),
            outbox=deps.processing.outbox(session),
            uow=session,
        )


async def build_transcription_deps(*, limits: AudioPreparationLimits) -> TranscriptionDeps:
    stack = AsyncExitStack()

    try:
        processing = await build_processing_deps()
        stack.push_async_callback(processing.close)

        stack.push_async_callback(storage.close)
        stack.push_async_callback(aitunnel_speech_recognizer.close)
        stack.push_async_callback(speechkit_async_speech_recognizer.close)

        from src.infra.vad.silero import SileroVoiceActivityDetector, get_silero_vad

        # Fail-fast and warm ONNX session before the first activity.
        get_silero_vad()

        return TranscriptionDeps(
            processing=processing,
            vad=SileroVoiceActivityDetector(),
            limits=limits,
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
    "async_recognizers",
    "audio_processor",
    "direct_recognizers",
    "get_transcription_deps",
    "inference_scope",
    "publication_scope",
    "session_factory",
    "storage",
    "transcription_deps_scope",
]
