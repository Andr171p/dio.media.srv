from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


class FakeObjectStorage:
    """In-memory object storage with conditional upload semantics."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.versions: dict[str, str] = {}
        self.upload_calls = 0
        self.download_calls = 0
        self.fail_download_once = False
        self.fail_upload_once = False

    async def upload_if_absent(self, data: bytes, key: str, content_type: str) -> bool:
        del content_type
        self.upload_calls += 1
        if self.fail_upload_once:
            self.fail_upload_once = False
            raise ConnectionError("Upload failed")
        if key in self.objects:
            return False
        self.objects[key] = data
        self.versions[key] = f"v-{len(self.versions) + 1}"
        return True

    async def put(self, data: bytes, key: str, content_type: str) -> str:
        del content_type
        self.upload_calls += 1
        self.objects[key] = data
        version = f"v-{len(self.versions) + 1}"
        self.versions[key] = version
        return version

    async def exists(self, key: str) -> bool:
        return key in self.objects

    async def read_bytes(self, key: str, *, max_bytes: int | None = None) -> bytes:
        self.download_calls += 1
        if self.fail_download_once:
            self.fail_download_once = False
            raise ConnectionError("Download failed")
        data = self.objects[key]
        if max_bytes is not None and len(data) > max_bytes:
            raise ValueError("Object exceeds size limit")
        return data

    @asynccontextmanager
    async def local_object(self, key: str, *, version_id: str | None = None) -> AsyncIterator[Path]:
        del version_id
        data = await self.read_bytes(key)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / Path(key).name
            path.write_bytes(data)
            yield path
