from typing import Annotated

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from typing_extensions import Doc


class ChecksumAlgorithm(StrEnum):
    SHA256 = "sha256"
    SHA512 = "sha512"
    CRC32C = "crc32c"


@dataclass(frozen=True, slots=True)
class Checksum:
    algorithm: ChecksumAlgorithm
    value: str


@dataclass(frozen=True, slots=True)
class FileMeta:
    """Подтверждённые характеристики файла."""

    filename: str
    content_type: str
    size_bytes: int
    checksum: ChecksumAlgorithm | None = None


@dataclass(frozen=True, slots=True)
class BlobRef:
    """Ссылка на физический объект в хранилище."""

    storage_id: Annotated[str, Doc("Стабильный идентификатор настроенного хранилища")]
    key: Annotated[str, Doc("непрозрачный для потребителя ключ объекта")]
    version_id: Annotated[
        str | None,
        Doc("версия физического объекта, если поддерживается провайдером"),
    ] = None


@dataclass(frozen=True, slots=True)
class AssetScope:
    """Область владения медиа-объектом."""

    organization_id: UUID
    namespace: str


@dataclass(frozen=True, slots=True)
class AssetRef:
    id: UUID
    type: str
