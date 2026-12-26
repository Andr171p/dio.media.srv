from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from ddf.infra.cache import InMemoryCache
from ddf.infra.logging import LoggingConfig, configure_logging
from fastapi import FastAPI

from src.api.dependencies import db, frame_extraction, ocr, storage, transcription, video_analysis, vision
from src.api.health import health_state
from src.application.auth import Auth


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncExitStack() as cleanup:
        # noinspection PyUnresolvedReferences
        runtime = app.state.observability
        if runtime is not None:
            cleanup.callback(runtime.shutdown)

        cleanup.push_async_callback(db.engine.dispose)
        cleanup.push_async_callback(storage.s3_client.close)

        speech_recognizers = transcription.create_speech_recognizers()
        for speech_recognizer in speech_recognizers.values():
            cleanup.push_async_callback(speech_recognizer.close)  # type: ignore[union-attr]

        transcription.setup_transcription_operation(speech_recognizers)
        ocr.setup_ocr_operation()
        vision.setup_vision_operation()
        video_analysis.setup_video_analysis_operation(speech_recognizers)
        frame_extraction.setup_frame_extraction_operation()

        logging_config = LoggingConfig()
        configure_logging(logging_config)

        # noinspection PyUnresolvedReferences
        app.state.auth_cache = InMemoryCache[Auth]()
        health_state.draining = False
        health_state.mark_started()
        try:
            yield
        finally:
            health_state.begin_shutdown()
