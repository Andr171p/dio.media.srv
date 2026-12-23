"""Гарантии ``load_prepared_image`` для нормализованных кадров видео.

Кадр из декодера уже PNG: повторное кодирование впустую тратит CPU на каждый inference step,
а пропущенный downscale отправляет в Vision изображение больше лимита профиля (стоимость и отказы
провайдера). Проверка sha256/size не даёт подать в модель подменённый или повреждённый объект.
"""

import hashlib

import pytest
from ddf.application.storage import StoredObjectRef
from ddf.application.storage.verification import StoredObjectConflictError

from src.application.images.dtos import NormalizedImageSource, PreparedImage, RawImageSource
from src.application.images.preparation import load_prepared_image
from src.application.vision.config import VisionConfig
from src.application.vision.types import VisionMode
from tests.support.fakes.storage import FakeObjectStorage
from tests.support.vision import build_vision_png

pytestmark = pytest.mark.unit

_FRAME_KEY = "processing/job/preparation/generation/frames/00000000.png"
_MAX_BYTES = 8 * 1024 * 1024
_FAST_MAX_SIDE = VisionConfig().resolve(VisionMode.FAST).max_image_side


class _SpyPreparer:
    def __init__(self) -> None:
        self.calls: list[int | None] = []

    async def prepare(self, content: bytes, /, *, max_side: int | None = None) -> PreparedImage:
        self.calls.append(max_side)
        side = max_side or 64
        return PreparedImage(content=b"resized:" + content[:8], mime_type="image/png", width=side, height=side)


def _store_frame(storage: FakeObjectStorage, width: int, height: int) -> tuple[bytes, NormalizedImageSource]:
    content = build_vision_png(width, height)
    storage.objects[_FRAME_KEY] = content
    ref = StoredObjectRef(key=_FRAME_KEY, sha256=hashlib.sha256(content).hexdigest(), size_bytes=len(content))
    return content, NormalizedImageSource(ref=ref, width=width, height=height, max_bytes=_MAX_BYTES)


@pytest.fixture
def storage() -> FakeObjectStorage:
    return FakeObjectStorage()


@pytest.fixture
def preparer() -> _SpyPreparer:
    return _SpyPreparer()


@pytest.mark.parametrize(
    ("width", "height"),
    [
        pytest.param(640, 360, id="below_limit"),
        pytest.param(1280, 720, id="side_equals_limit"),
    ],
)
async def test_frame_is_returned_without_reencoding_when_it_fits_max_side(
    width: int,
    height: int,
    storage: FakeObjectStorage,
    preparer: _SpyPreparer,
) -> None:
    content, source = _store_frame(storage, width, height)

    image = await load_prepared_image(source, storage=storage, preparer=preparer, max_side=_FAST_MAX_SIDE)

    assert preparer.calls == []
    assert image == PreparedImage(content=content, mime_type="image/png", width=width, height=height)


async def test_frame_is_returned_without_reencoding_when_max_side_is_not_set(
    storage: FakeObjectStorage,
    preparer: _SpyPreparer,
) -> None:
    content, source = _store_frame(storage, 1920, 1080)

    image = await load_prepared_image(source, storage=storage, preparer=preparer)

    assert preparer.calls == []
    assert image.content == content
    assert (image.width, image.height) == (1920, 1080)


async def test_frame_is_downscaled_once_when_larger_than_fast_profile_side(
    storage: FakeObjectStorage,
    preparer: _SpyPreparer,
) -> None:
    _, source = _store_frame(storage, 1920, 1080)

    image = await load_prepared_image(source, storage=storage, preparer=preparer, max_side=_FAST_MAX_SIDE)

    assert preparer.calls == [_FAST_MAX_SIDE]
    assert image.width == _FAST_MAX_SIDE


async def test_raw_source_is_always_normalized(storage: FakeObjectStorage, preparer: _SpyPreparer) -> None:
    _, normalized = _store_frame(storage, 640, 360)
    source = RawImageSource(ref=normalized.ref, max_bytes=_MAX_BYTES)

    await load_prepared_image(source, storage=storage, preparer=preparer)

    assert preparer.calls == [None]


async def test_frame_is_rejected_when_stored_checksum_differs(
    storage: FakeObjectStorage,
    preparer: _SpyPreparer,
) -> None:
    content, source = _store_frame(storage, 640, 360)
    storage.objects[_FRAME_KEY] = bytes(reversed(content))

    with pytest.raises(StoredObjectConflictError, match="checksum mismatch"):
        await load_prepared_image(source, storage=storage, preparer=preparer, max_side=_FAST_MAX_SIDE)

    assert preparer.calls == []


async def test_frame_is_rejected_when_stored_size_differs(
    storage: FakeObjectStorage,
    preparer: _SpyPreparer,
) -> None:
    content, source = _store_frame(storage, 640, 360)
    storage.objects[_FRAME_KEY] = content[:-1]

    with pytest.raises(StoredObjectConflictError, match="size mismatch"):
        await load_prepared_image(source, storage=storage, preparer=preparer, max_side=_FAST_MAX_SIDE)

    assert preparer.calls == []
