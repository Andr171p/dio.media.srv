from .vad import SileroVad

_silero_vad: SileroVad | None = None


def get_silero_vad() -> SileroVad:
    global _silero_vad  # noqa: PLW0603

    if _silero_vad is None:
        from .config import SileroVadConfig

        config = SileroVadConfig()  # type: ignore
        _silero_vad = SileroVad(config)

    return _silero_vad
