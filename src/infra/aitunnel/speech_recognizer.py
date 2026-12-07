from pathlib import Path

from openai import AsyncOpenAI, omit
from openai.types.audio import TranscriptionDiarized, TranscriptionVerbose

from src.application.inference import InferenceResponse
from src.application.transcription import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord

from .config import AiTunnelConfig


class AiTunnelSpeechRecognizer:
    def __init__(self, config: AiTunnelConfig) -> None:
        self._config = config
        self._client = AsyncOpenAI(
            api_key=self._config.api_key.get_secret_value(),
            base_url=str(self._config.base_url),
            timeout=self._config.timeout,
        )

    async def recognize(
        self,
        audio: Path,
        spec: TranscriptionSpec,
        *,
        model: str
    ) -> InferenceResponse[Transcript]:
        ...
