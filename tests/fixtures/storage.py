from collections.abc import Iterator

import pytest
from botocore.client import BaseClient
from botocore.config import Config
from botocore.session import Session
from ddf.infra.s3 import S3Client, S3Config
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import (
    CompositeWaitStrategy,
    HttpWaitStrategy,
    LogMessageWaitStrategy,
)

TEST_BUCKET = "media-originals"
TEST_ACCESS_KEY = "media"
TEST_SECRET_KEY = "media-test-secret"
RUSTFS_IMAGE = "rustfs/rustfs:1.0.1"
RUSTFS_PORT = 9000


class MediaRustfsContainer(DockerContainer):
    """RustFS for integration tests — same image family as local compose."""

    def __init__(
        self,
        *,
        image: str = RUSTFS_IMAGE,
        access_key: str = TEST_ACCESS_KEY,
        secret_key: str = TEST_SECRET_KEY,
        port: int = RUSTFS_PORT,
    ) -> None:
        # Log wait first: on Docker Desktop ports may not be mapped the instant the
        # container is "running", so bare HttpWaitStrategy fails early.
        super().__init__(
            image,
            _wait_strategy=CompositeWaitStrategy(
                LogMessageWaitStrategy("Starting: /usr/bin/rustfs"),
                HttpWaitStrategy(port, path="/health"),
            ),
        )
        self.port = port
        self.access_key = access_key
        self.secret_key = secret_key
        self.with_exposed_ports(port)
        self.with_env("RUSTFS_ACCESS_KEY", access_key)
        self.with_env("RUSTFS_SECRET_KEY", secret_key)
        self.with_env("RUSTFS_VOLUMES", "/data")
        self.with_env("RUSTFS_ADDRESS", f":{port}")
        self.with_env("RUSTFS_CONSOLE_ENABLE", "false")

    def get_url(self) -> str:
        return f"http://{self.get_container_host_ip()}:{self.get_exposed_port(self.port)}"

    def get_client(self) -> BaseClient:
        return Session().create_client(
            "s3",
            endpoint_url=self.get_url(),
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name="us-east-1",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def get_config(self) -> dict[str, str]:
        host_ip = self.get_container_host_ip()
        exposed_port = self.get_exposed_port(self.port)
        return {
            "endpoint": f"{host_ip}:{exposed_port}",
            "access_key": self.access_key,
            "secret_key": self.secret_key,
        }


@pytest.fixture(scope="session")
def storage_container() -> Iterator[MediaRustfsContainer]:
    container = MediaRustfsContainer()
    with container:
        client = container.get_client()
        buckets = {bucket["Name"] for bucket in client.list_buckets().get("Buckets", [])}
        if TEST_BUCKET not in buckets:
            client.create_bucket(Bucket=TEST_BUCKET)
        client.put_bucket_versioning(
            Bucket=TEST_BUCKET,
            VersioningConfiguration={"Status": "Enabled"},
        )
        yield container


@pytest.fixture(scope="session")
def s3_config(storage_container: MediaRustfsContainer) -> S3Config:
    endpoint = storage_container.get_config()["endpoint"]
    return S3Config(
        access_key=TEST_ACCESS_KEY,
        secret_key=TEST_SECRET_KEY,
        endpoint_url=f"http://{endpoint}",
        bucket=TEST_BUCKET,
        region="us-east-1",
        addressing_style="path",
    )


@pytest.fixture
def storage_bucket(storage_container: MediaRustfsContainer) -> str:
    """Очищает все версии объектов бакета между тестами."""
    client = storage_container.get_client()
    paginator = client.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=TEST_BUCKET):
        to_delete = [
            {"Key": item["Key"], "VersionId": item["VersionId"]}
            for item in (*page.get("Versions", ()), *page.get("DeleteMarkers", ()))
        ]
        if to_delete:
            client.delete_objects(Bucket=TEST_BUCKET, Delete={"Objects": to_delete, "Quiet": True})
    return TEST_BUCKET


@pytest.fixture
def s3_client(s3_config: S3Config, storage_bucket: str) -> Iterator[S3Client]:
    client = S3Client(s3_config)
    yield client
