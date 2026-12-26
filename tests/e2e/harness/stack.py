from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from tests.e2e.harness.env import (
    ROOT,
    SIMULATOR_BASE_URL,
    SIMULATOR_HOST,
    SIMULATOR_PORT,
    ProviderMode,
    apply_e2e_env,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.getenv("MEDIA_E2E_PORT", "18080"))
LOG_DIR = ROOT / "tests" / "e2e" / ".logs"


def _port_open(host: str, port: int, *, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def infra_available() -> bool:
    """True when compose Postgres + Temporal (+ optional S3) look reachable."""
    apply_e2e_env()
    pg_port = int(os.getenv("POSTGRES_PORT", "5435"))
    temporal = os.getenv("TEMPORAL_ADDRESS", "localhost:7233")
    temporal_host, _, temporal_port_s = temporal.partition(":")
    temporal_port = int(temporal_port_s or "7233")
    s3_url = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")
    s3_host = "localhost"
    s3_port = 9000
    if "://" in s3_url:
        from urllib.parse import urlparse

        parsed = urlparse(s3_url)
        s3_host = parsed.hostname or "localhost"
        s3_port = parsed.port or 9000

    rabbit_port = int(os.getenv("RABBIT_PORT", "5672"))

    return (
        _port_open("127.0.0.1", pg_port)
        and _port_open(temporal_host or "127.0.0.1", temporal_port)
        and _port_open(s3_host, s3_port)
        and _port_open("127.0.0.1", rabbit_port)
    )


def _run_alembic(*, providers: ProviderMode = "simulator") -> None:
    from alembic import command
    from alembic.config import Config
    from ddf.infra.database.sqlalchemy import PostgresConfig

    apply_e2e_env(providers=providers)
    pg = PostgresConfig()
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", pg.uri.replace("+asyncpg", ""))
    command.upgrade(config, "head")


def _ensure_bucket_versioning(*, providers: ProviderMode = "simulator") -> None:
    apply_e2e_env(providers=providers)
    try:
        import boto3
        from botocore.client import Config
    except ImportError:
        return

    endpoint = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")
    bucket = os.getenv("S3_BUCKET", "media-originals")
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.getenv("S3_ACCESS_KEY", "media"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY", "media-dev-secret"),
        region_name=os.getenv("S3_REGION", "us-east-1"),
        config=Config(signature_version="s3v4"),
    )
    with suppress(Exception):
        client.put_bucket_versioning(
            Bucket=bucket,
            VersioningConfiguration={"Status": "Enabled"},
        )


@dataclass
class ManagedStack:
    base_url: str
    token: str = "e2e-managed-token"
    namespace: str = "e2e"
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    simulator_url: str = SIMULATOR_BASE_URL
    providers: ProviderMode = "simulator"
    _processes: list[subprocess.Popen[bytes]] = field(default_factory=list)
    _process_names: list[str] = field(default_factory=list)
    _log_files: list = field(default_factory=list)

    @property
    def headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "X-Media-Namespace": self.namespace,
            "Content-Type": "application/json",
        }

    def _child_env(self, *, otel_service: str | None = None) -> dict[str, str]:
        apply_e2e_env(providers=self.providers)
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["MEDIA_PROVIDER_MODE"] = self.providers
        env.setdefault("S3_BUCKET", env.get("S3_ORIGINALS_BUCKET", "media-originals"))
        env.setdefault("SRV_IAM_BASE_URL", "http://127.0.0.1:9")
        env.setdefault("UPLOAD_MULTIPART_THRESHOLD_BYTES", str(5 * 1024 * 1024))
        env.setdefault("UPLOAD_MULTIPART_PART_SIZE_BYTES", str(5 * 1024 * 1024))
        if os.getenv("OBSERVABILITY_ENABLED", "").lower() in {"1", "true", "yes"}:
            env["OBSERVABILITY_ENABLED"] = "true"
            env.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")
            if otel_service:
                env["OTEL_SERVICE_NAME"] = otel_service
        return env

    def _spawn(
        self,
        args: list[str],
        log_name: str,
        *,
        otel_service: str | None = None,
    ) -> subprocess.Popen[bytes]:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOG_DIR / log_name
        log_file = log_path.open("wb")
        process = subprocess.Popen(
            args,
            cwd=str(ROOT),
            env=self._child_env(otel_service=otel_service),
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        self._processes.append(process)
        self._process_names.append(log_name)
        self._log_files.append(log_file)
        return process

    def processes_named(self, substring: str) -> list[tuple[str, subprocess.Popen[bytes]]]:
        return [
            (name, process)
            for name, process in zip(self._process_names, self._processes, strict=True)
            if substring in name and process.poll() is None and process.pid
        ]

    def start(self) -> None:
        apply_e2e_env(providers=self.providers)
        _run_alembic(providers=self.providers)
        _ensure_bucket_versioning(providers=self.providers)
        apply_e2e_env(providers=self.providers)

        if self.providers == "simulator":
            self._spawn(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "tests.support.provider_simulator.app:app",
                    "--host",
                    SIMULATOR_HOST,
                    "--port",
                    str(SIMULATOR_PORT),
                    "--log-level",
                    "warning",
                ],
                "simulator.log",
            )
            self._wait_url(f"{self.simulator_url}/health", label="simulator")

        self._spawn(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tests.e2e.harness.app:app",
                "--host",
                self.host,
                "--port",
                str(self.port),
                "--log-level",
                "info",
            ],
            "api.log",
            otel_service="media-api",
        )
        self._spawn(
            [sys.executable, "-m", "tests.e2e.harness.workers"],
            "workers-media.log",
            otel_service="media-workers-media",
        )
        self._spawn(
            [sys.executable, "-m", "src.bootstrap.workers", "processing"],
            "workers-processing.log",
            otel_service="media-workers-processing",
        )
        transcription_replicas = max(1, int(os.getenv("MEDIA_E2E_TRANSCRIPTION_REPLICAS", "1")))
        for index in range(transcription_replicas):
            suffix = "" if index == 0 else f"-{index + 1}"
            self._spawn(
                [sys.executable, "-m", "src.bootstrap.workers", "transcription"],
                f"workers-transcription{suffix}.log",
                otel_service=f"media-workers-transcription{suffix}",
            )
        ocr_local_replicas = max(0, int(os.getenv("MEDIA_E2E_OCR_LOCAL_REPLICAS", "1")))
        for index in range(ocr_local_replicas):
            suffix = "" if index == 0 else f"-{index + 1}"
            self._spawn(
                [sys.executable, "-m", "src.bootstrap.workers", "ocr-local"],
                f"workers-ocr-local{suffix}.log",
                otel_service=f"media-workers-ocr-local{suffix}",
            )
        ocr_cloud_replicas = max(0, int(os.getenv("MEDIA_E2E_OCR_CLOUD_REPLICAS", "1")))
        for index in range(ocr_cloud_replicas):
            suffix = "" if index == 0 else f"-{index + 1}"
            self._spawn(
                [sys.executable, "-m", "src.bootstrap.workers", "ocr-cloud"],
                f"workers-ocr-cloud{suffix}.log",
                otel_service=f"media-workers-ocr-cloud{suffix}",
            )
        self._spawn(
            [sys.executable, "-m", "src.bootstrap.workers", "vision"],
            "workers-vision.log",
            otel_service="media-workers-vision",
        )
        video_replicas = max(0, int(os.getenv("MEDIA_E2E_VIDEO_REPLICAS", "1")))
        for index in range(video_replicas):
            suffix = "" if index == 0 else f"-{index + 1}"
            self._spawn(
                [sys.executable, "-m", "src.bootstrap.workers", "video"],
                f"workers-video{suffix}.log",
                otel_service=f"media-workers-video{suffix}",
            )
        self._spawn(
            [sys.executable, "-m", "tests.e2e.harness.relay"],
            "relay.log",
            otel_service="media-outbox-relay",
        )
        self._wait_url(f"{self.base_url}/openapi.json", label="api")
        # Fail fast if a worker died during boot (e.g. missing optional deps).
        time.sleep(1.5)
        for process in self._processes:
            if process.poll() is not None:
                raise RuntimeError(
                    f"Managed E2E process exited early (pid={process.pid}, code={process.returncode}). "
                    f"See logs in {LOG_DIR}"
                )

    def _wait_url(self, url: str, *, label: str, timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            for process in self._processes:
                if process.poll() is not None:
                    raise RuntimeError(
                        f"Managed E2E process exited early (pid={process.pid}, code={process.returncode}). "
                        f"See logs in {LOG_DIR}"
                    )
            try:
                response = httpx.get(url, timeout=2.0)
                if response.status_code == 200:
                    return
            except Exception as exc:
                last_error = exc
            time.sleep(0.25)
        raise RuntimeError(f"{label} did not become ready at {url}: {last_error}")

    def stop(self) -> None:
        for process in self._processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        for log_file in self._log_files:
            with suppress(Exception):
                log_file.close()
        self._processes.clear()
        self._process_names.clear()
        self._log_files.clear()
