# Test resources

Static fixtures used by tests. Keep corporate recordings out of git; prefer
synthetic PCM/WAV generated in fixtures or small licensed samples.

| Path | Contents |
|---|---|
| `audio/` | Controlled WAV/PCM samples for FFmpeg and VAD integration |
| `models/silero_vad.onnx` | Silero VAD ONNX (~2.2 MiB) for e2e + transcription image |
| `providers/aitunnel/` | Anonymized AI Tunnel JSON responses |
| `providers/speechkit/` | Anonymized SpeechKit JSON responses |
| `temporal/histories/` | Workflow histories for Temporal Replayer |

## Silero VAD model

Source: [snakers4/silero-vad](https://github.com/snakers4/silero-vad) (`src/silero_vad/data/silero_vad.onnx`, tag `v5.1`).

Confirm license for the chosen tag before commercial production (upstream historically mixed CC BY-NC badge vs MIT; newer releases state MIT).

### Local / tests

```bash
# already committed; re-download if missing:
mkdir -p tests/resources/models .models
curl -L -o tests/resources/models/silero_vad.onnx \
  "https://github.com/snakers4/silero-vad/raw/v5.1/src/silero_vad/data/silero_vad.onnx"

# e2e / transcription locally need the onnx dependency group:
uv sync --group test --group onnx
```

Managed e2e sets `SILERO_VAD_MODEL_PATH` to that file (override via env). Local scratch may live in gitignored `.models/`.

### CI

`e2e-setup.sh` ensures the ONNX file exists. E2E nightly syncs with `test,onnx`. Unit/integration do **not** install `onnx` and do not need the model.

### Production images

| Image target | Contents |
|---|---|
| `api` (default `docker build`) | App + main deps only — **no** `onnxruntime`, **no** Silero weights |
| `transcription` | App + `--group onnx` + `ffmpeg` + `/models/silero_vad.onnx` |

```bash
docker build -t dio-media-srv:local .
docker build --target transcription -t dio-media-srv:transcription .
```

Transcription sets `SILERO_VAD_MODEL_PATH=/models/silero_vad.onnx` by default.
