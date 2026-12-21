from collections.abc import Mapping
from functools import partial

from src.application.processing import operations
from src.application.transcription import TranscriptionSpec, preparation
from src.application.transcription.config import TranscriptionConfig
from src.application.transcription.recognizer import AnySpeechRecognizer
from src.infra.providers.aitunnel import AiTunnelConfig, AiTunnelSpeechRecognizer
from src.infra.providers.yandex_cloud.speechkit import SpeechKitConfig
from src.infra.providers.yandex_cloud.speechkit.asynchronous import SpeechKitAsyncSpeechRecognizer

TRANSCRIBE_OPERATION = "transcribe"


def create_speech_recognizers() -> Mapping[str, AnySpeechRecognizer]:
    aitunnel_config = AiTunnelConfig()  # type: ignore[call-arg]
    aitunnel_speech_recognizer = AiTunnelSpeechRecognizer(aitunnel_config)

    speechkit_config = SpeechKitConfig()  # type: ignore[call-arg]
    speechkit_async_speech_recognizer = SpeechKitAsyncSpeechRecognizer(speechkit_config)

    return {
        "aitunnel": aitunnel_speech_recognizer,
        "yandex_cloud": speechkit_async_speech_recognizer,
    }


def setup_transcription_operation(recognizers: Mapping[str, AnySpeechRecognizer]) -> None:
    prepare = partial(
        preparation.prepare_transcription,
        config=TranscriptionConfig(),  # type: ignore[call-arg]
        recognizers=recognizers,
    )
    operations.register_operation(TRANSCRIBE_OPERATION, TranscriptionSpec)(prepare)


__all__ = ["TRANSCRIBE_OPERATION", "create_speech_recognizers", "setup_transcription_operation"]
