from .config import MediaToolsConfig


class FFmpegAudioProcessor:
    def __init__(self, config: MediaToolsConfig) -> None:
        self._config = config

    async def probe(self): ...
