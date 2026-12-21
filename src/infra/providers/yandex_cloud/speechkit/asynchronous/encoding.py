import base64
import wave
from pathlib import Path

import anyio

_EXPECTED_CHANNELS = 1
_EXPECTED_SAMPLE_WIDTH_BYTES = 2  # PCM16
_EXPECTED_SAMPLE_RATE_HZ = 16_000
_EXPECTED_COMPRESSION_TYPE = "NONE"
_MAX_DURATION_SECONDS = 4 * 3600
_MAX_FRAMES = _EXPECTED_SAMPLE_RATE_HZ * _MAX_DURATION_SECONDS


def _encode_wav_sync(audio: Path, *, max_file_bytes: int) -> str:
    with audio.open("rb") as file:
        with wave.open(file, "rb") as wav:
            if (
                wav.getnchannels() != _EXPECTED_CHANNELS
                or wav.getsampwidth() != _EXPECTED_SAMPLE_WIDTH_BYTES
                or wav.getframerate() != _EXPECTED_SAMPLE_RATE_HZ
                or wav.getcomptype() != _EXPECTED_COMPRESSION_TYPE
            ):
                raise ValueError("Expected mono PCM16 WAV at 16 kHz")

            if not 0 < wav.getnframes() <= _MAX_FRAMES:
                raise ValueError("Invalid audio duration")

        file.seek(0)
        data = file.read(max_file_bytes + 1)

        if len(data) > max_file_bytes:
            raise ValueError("Audio exceeds SpeechKit inline size limit")

    return base64.b64encode(data).decode("ascii")


async def encode_wav(audio: Path, *, max_file_bytes: int) -> str:
    return await anyio.to_thread.run_sync(lambda: _encode_wav_sync(audio, max_file_bytes=max_file_bytes))


__all__ = ["encode_wav"]
