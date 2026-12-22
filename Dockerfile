FROM python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS python-base
FROM ghcr.io/astral-sh/uv:0.11.1@sha256:fc93e9ecd7218e9ec8fba117af89348eef8fd2463c50c13347478769aaedd0ce AS uv

# --- Python deps (API / media / processing / relay — без VAD) -----------------
FROM python-base AS dependencies
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --no-install-project --no-editable

# --- Python deps (transcription — + onnxruntime / numpy) ---------------------
FROM python-base AS dependencies-transcription
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --group onnx --no-install-project --no-editable

# --- Python deps (video — + PyAV / numpy / pyvips) ---------------------------
FROM python-base AS dependencies-video
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --group video --group imaging --no-install-project --no-editable

# --- Shared runtime base -----------------------------------------------------
FROM python-base AS runtime-base
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends libmagic1t64 \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes pip \
    && rm -rf /usr/local/lib/python3.14/ensurepip \
    && groupadd --gid 10001 media \
    && useradd --uid 10001 --gid media --create-home media

COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY src/ ./src/

# --- Transcription worker (ffmpeg + VAD deps + Silero weights) ---------------
FROM runtime-base AS transcription
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=dependencies-transcription /app/.venv ./.venv
COPY tests/resources/models/silero_vad.onnx /models/silero_vad.onnx
RUN chown -R media:media /app /models

ENV SILERO_VAD_MODEL_PATH=/models/silero_vad.onnx
USER media
CMD ["python", "-m", "src.bootstrap.workers", "transcription"]

# --- Video worker (ffprobe/ffmpeg + libvips для PNG-кадров) -------------------
FROM runtime-base AS video
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libvips42t64 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=dependencies-video /app/.venv ./.venv
RUN chown -R media:media /app

USER media
CMD ["python", "-m", "src.bootstrap.workers", "video"]

# --- API / default image (последний stage = default `docker build`) ----------
FROM runtime-base AS api
COPY --from=dependencies /app/.venv ./.venv
RUN chown -R media:media /app
USER media
EXPOSE 8000
CMD ["uvicorn", "src.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
