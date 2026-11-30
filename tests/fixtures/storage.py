from collections.abc import Iterator

import pytest
from ddf.infra.s3 import S3Client, S3Config
from minio import Minio
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

TEST_BUCKET = "media-originals"
TEST_ACCESS_KEY = "media"
TEST_SECRET_KEY = "media-test-secret"
MINIO_IMAGE = "minio/minio:latest"
MINIO_PORT = 9000


class MediaMinioContainer(DockerContainer):
    """MinIO for integration tests — log-based wait avoids flaky HTTP/port readiness on Windows."""

    def __init__(
        self,
        *,
        image: str = MINIO_IMAGE,
        access_key: str = TEST_ACCESS_KEY,
        secret_key: str = TEST_SECRET_KEY,
        port: int = MINIO_PORT,
    ) -> None:
        super().__init__(
            image,
            _wait_strategy=LogMessageWaitStrategy("Object Storage Server"),
        )
        self.port = port
        self.access_key = access_key
        self.secret_key = secret_key
        self.with_exposed_ports(port)
        self.with_env("MINIO_ROOT_USER", access_key)
        self.with_env("MINIO_ROOT_PASSWORD", secret_key)
        self.with_command(f"server /data --address :{port}")

    def get_client(self, **kwargs: object) -> Minio:
        host_ip = self.get_container_host_ip()
        exposed_port = self.get_exposed_port(self.port)
        return Minio(
            endpoint=f"{host_ip}:{exposed_port}",
            access_key=self.access_key,
            secret_key=self.secret_key,
            secure=False,
            **kwargs,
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
def storage_container() -> Iterator[MediaMinioContainer]:
    from minio.commonconfig import ENABLED
    from minio.versioningconfig import VersioningConfig

    container = MediaMinioContainer()
    with container:
        client = container.get_client()
        if not client.bucket_exists(TEST_BUCKET):
            client.make_bucket(TEST_BUCKET)
        client.set_bucket_versioning(TEST_BUCKET, VersioningConfig(ENABLED))
        yield container


@pytest.fixture(scope="session")
def s3_config(storage_container: MediaMinioContainer) -> S3Config:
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
def storage_bucket(storage_container: MediaMinioContainer) -> str:
    """Очищает все версии объектов бакета между тестами."""
    client = storage_container.get_client()
    for obj in client.list_objects(TEST_BUCKET, recursive=True, include_version=True):
        client.remove_object(TEST_BUCKET, obj.object_name, version_id=obj.version_id)
    return TEST_BUCKET


@pytest.fixture
def s3_client(s3_config: S3Config, storage_bucket: str) -> Iterator[S3Client]:
    client = S3Client(s3_config)
    yield client
