"""Гарантии ``extract_frames``: публикация кадров, hold-last, retry без decode, CAS и отказы.

Провал означает повторное декодирование при retry activity, чужой checkpoint,
пропуск кадра другого timestamp или публикацию результата без файлов в workspace.
"""

from typing import Literal

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

import pytest
from ddf.application.storage import AsyncReadable

from src.application.frame_extraction.commands import extract_frames
from src.application.frame_extraction.config import FrameExtractionConfig
from src.application.frame_extraction.dtos import ExtractFramesManifest, ExtractFramesResult, ExtractFramesSpec
from src.application.frame_extraction.exceptions import ExtractionConflictError
from src.application.frame_extraction.keys import (
    extraction_manifest_key,
    frame_artifact_type,
    frame_filename,
    frame_result_key,
)
from src.application.images.dtos import PreparedImage
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.video.exceptions import InvalidVideoTimestampError, VideoLimitExceededError
from src.application.video.extraction import LocalExtractedFrames
from src.application.video.frame_extractor import DecodedVideoFrame
from src.application.video.probe import VideoInfo, VideoStream
from src.domain.assets import generated_asset_id
from src.domain.processing import ProcessingJob, ProcessingStatus
from tests.support.fakes.storage import FakeObjectStorage

pytestmark = pytest.mark.unit

_SOURCE_KEY = "assets/demo.mp4"
_DURATION_MS = 4_000
_FRAME_WIDTH = 64
_FRAME_HEIGHT = 36

_VIDEO_STREAM = VideoStream(
    index=0,
    codec="h264",
    width=_FRAME_WIDTH,
    height=_FRAME_HEIGHT,
    average_fps=Fraction(25),
    start_us=0,
    duration_us=_DURATION_MS * 1_000,
    is_default=True,
)
_VIDEO_INFO = VideoInfo(
    formats=("mov", "mp4"),
    origin_us=0,
    duration_ms=_DURATION_MS,
    video_streams=(_VIDEO_STREAM,),
    audio_streams=(),
)

type JobFactory = Callable[..., ProcessingJob]


class _WorkspaceStorage(FakeObjectStorage):
    """FakeObjectStorage с ``upload_stream`` (нужен ``ddf.upload_file``) и журналом чтений по ключам."""

    def __init__(self) -> None:
        super().__init__()
        self.downloaded_keys: list[str] = []
        self.before_conditional_upload: Callable[[str, bytes], None] | None = None

    async def upload_stream(
        self,
        file_stream: AsyncReadable,
        storage_key: str,
        content_type: str,
        chunk_size: int = 5 * 1024 * 1024,
    ) -> None:
        del chunk_size
        await self.put(await file_stream.read(), storage_key, content_type)

    async def upload_if_absent(self, data: bytes, key: str, content_type: str) -> bool:
        if self.before_conditional_upload is not None:
            self.before_conditional_upload(key, data)
        return await super().upload_if_absent(data, key, content_type)

    async def download_stream(
        self,
        storage_key: str,
        chunk_size: int = 1024,
        *,
        version_id: str | None = None,
    ) -> AsyncIterator[bytes]:
        self.downloaded_keys.append(storage_key)
        async for chunk in super().download_stream(storage_key, chunk_size, version_id=version_id):
            yield chunk


class _SpyProber:
    def __init__(self, info: VideoInfo = _VIDEO_INFO) -> None:
        self.info = info
        self.calls = 0

    async def probe(self, source: Path) -> VideoInfo:
        del source
        self.calls += 1
        return self.info


class _FakeExtractor:
    """Отдаёт кадры по одному: hold-last ``actual_ms`` задаётся картой, иначе совпадает с requested."""

    def __init__(
        self,
        *,
        actual_ms: Mapping[int, int] | None = None,
        payload: bytes = b"frame-bytes",
    ) -> None:
        self.actual_ms = dict(actual_ms or {})
        self.payload = payload
        self.calls = 0

    @contextmanager
    def extract_frames(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        timestamps_ms: tuple[int, ...],
        max_side: int,
        image_format: Literal["png", "jpeg"],
        jpeg_quality: int = 90,
        jpeg_subsample: Literal["444"] = "444",
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[Iterator[DecodedVideoFrame]]:
        del source, stream_index, origin_us, max_side, jpeg_quality, jpeg_subsample, cancelled
        self.calls += 1
        yield self._iter_frames(timestamps_ms, image_format)

    def _iter_frames(
        self,
        timestamps_ms: tuple[int, ...],
        image_format: Literal["png", "jpeg"],
    ) -> Iterator[DecodedVideoFrame]:
        mime_type: Literal["image/png", "image/jpeg"] = "image/jpeg" if image_format == "jpeg" else "image/png"
        for requested_ms in timestamps_ms:
            yield DecodedVideoFrame(
                requested_ms=requested_ms,
                actual_ms=self.actual_ms.get(requested_ms, requested_ms),
                image=PreparedImage(
                    content=self.payload + str(requested_ms).encode(),
                    mime_type=mime_type,
                    width=_FRAME_WIDTH,
                    height=_FRAME_HEIGHT,
                ),
            )


async def run_frames(work: Callable[[Callable[[], bool]], LocalExtractedFrames]) -> LocalExtractedFrames:
    return await asyncio.to_thread(work, lambda: False)


@pytest.fixture
def storage() -> _WorkspaceStorage:
    storage = _WorkspaceStorage()
    storage.objects[_SOURCE_KEY] = b"fake-mp4-container"
    storage.versions[_SOURCE_KEY] = "v-source"
    return storage


async def _extract(
    job: ProcessingJob,
    storage: _WorkspaceStorage,
    *,
    prober: _SpyProber | None = None,
    extractor: _FakeExtractor | None = None,
    config: FrameExtractionConfig | None = None,
) -> ExtractFramesResult:
    return await extract_frames(
        job,
        source_key=_SOURCE_KEY,
        source_version_id=storage.versions[_SOURCE_KEY],
        storage=storage,
        prober=prober or _SpyProber(),
        extractor=extractor or _FakeExtractor(),
        run_frames=run_frames,
        config=config or FrameExtractionConfig(),
    )


async def test_publishes_requested_frames_and_manifest_when_job_is_running(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    spec = ExtractFramesSpec(timestamps_ms=(0, 1500))
    job = make_extract_job(spec)

    result = await _extract(job, storage)

    assert result.duration_ms == _DURATION_MS
    assert [frame.requested_ms for frame in result.frames] == [0, 1500]
    assert [frame.actual_ms for frame in result.frames] == [0, 1500]
    for frame in result.frames:
        artifact_type = frame_artifact_type(frame.requested_ms)
        result_key = frame_result_key(job.id, frame_filename(frame.requested_ms, spec.format))
        assert frame.artifact.id == generated_asset_id(job.id, f"frame:{frame.requested_ms}")
        assert frame.artifact.type == artifact_type
        assert result_key == f"processing/{job.id}/result/frame-{frame.requested_ms}.jpg"
        assert result_key in storage.objects
        assert storage.content_types[result_key] == "image/jpeg"
        assert (frame.width, frame.height) == (_FRAME_WIDTH, _FRAME_HEIGHT)
    manifest_key = extraction_manifest_key(job.id)
    assert manifest_key == f"processing/{job.id}/extraction/manifest.json"
    stored = ExtractFramesManifest.model_validate_json(storage.objects[manifest_key])
    assert tuple(record.frame for record in stored.frames) == result.frames


async def test_preserves_hold_last_actual_timestamp_when_extractor_returns_earlier_frame(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(3000,)))
    extractor = _FakeExtractor(actual_ms={3000: 2000})

    result = await _extract(job, storage, extractor=extractor)

    assert len(result.frames) == 1
    assert result.frames[0].requested_ms == 3000
    assert result.frames[0].actual_ms == 2000


async def test_retry_returns_checkpoint_without_reprobe_or_redecode(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0, 1500)))
    published = await _extract(job, storage)
    retry_prober = _SpyProber()
    retry_extractor = _FakeExtractor()

    result = await _extract(job, storage, prober=retry_prober, extractor=retry_extractor)

    assert result == published
    assert retry_extractor.calls == 0
    assert retry_prober.calls == 0


async def test_rejects_published_manifest_without_extracting_when_fingerprint_is_foreign(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0,)))
    await _extract(job, storage)
    manifest_key = extraction_manifest_key(job.id)
    published = ExtractFramesManifest.model_validate_json(storage.objects[manifest_key])
    foreign = published.model_copy(update={"fingerprint": "foreign-fingerprint"})
    storage.objects[manifest_key] = foreign.model_dump_json().encode()
    extractor = _FakeExtractor()
    prober = _SpyProber()

    with pytest.raises(ExtractionConflictError):
        await _extract(job, storage, prober=prober, extractor=extractor)

    assert extractor.calls == 0
    assert prober.calls == 0


async def test_rejects_published_manifest_without_extracting_when_it_is_invalid(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0,)))
    storage.objects[extraction_manifest_key(job.id)] = b"{truncated"
    extractor = _FakeExtractor()
    prober = _SpyProber()

    with pytest.raises(ExtractionConflictError):
        await _extract(job, storage, prober=prober, extractor=extractor)

    assert extractor.calls == 0
    assert prober.calls == 0


async def test_rejects_timestamp_when_it_exceeds_video_duration(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(4001,)))
    extractor = _FakeExtractor()

    with pytest.raises(InvalidVideoTimestampError):
        await _extract(job, storage, extractor=extractor)

    assert extractor.calls == 0
    assert extraction_manifest_key(job.id) not in storage.objects


async def test_extraction_is_refused_when_job_is_not_running(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0,)), status=ProcessingStatus.PENDING)
    extractor = _FakeExtractor()
    prober = _SpyProber()

    with pytest.raises(ProcessingNotRunningError):
        await _extract(job, storage, prober=prober, extractor=extractor)

    assert extractor.calls == 0
    assert prober.calls == 0
    assert storage.downloaded_keys == []


async def test_rejects_frames_when_max_frames_bytes_is_too_small(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0,)))
    extractor = _FakeExtractor(payload=b"x" * 32)

    with pytest.raises(VideoLimitExceededError):
        await _extract(job, storage, extractor=extractor, config=FrameExtractionConfig(max_frames_bytes=8))

    assert extraction_manifest_key(job.id) not in storage.objects


async def test_writes_png_artifacts_when_format_is_png(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    spec = ExtractFramesSpec(timestamps_ms=(0, 1500), format="png")
    job = make_extract_job(spec)

    result = await _extract(job, storage)

    for frame in result.frames:
        result_key = f"processing/{job.id}/result/frame-{frame.requested_ms}.png"
        assert result_key in storage.objects
        assert storage.content_types[result_key] == "image/png"
        assert f"processing/{job.id}/result/frame-{frame.requested_ms}.jpg" not in storage.objects


async def test_returns_winner_manifest_when_conditional_publish_loses_race(
    make_extract_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_extract_job(ExtractFramesSpec(timestamps_ms=(0,)))
    winner_actual_ms = 1234

    def _publish_competitor(key: str, content: bytes) -> None:
        loser = ExtractFramesManifest.model_validate_json(content)
        frames = tuple(
            record.model_copy(update={"frame": record.frame.model_copy(update={"actual_ms": winner_actual_ms})})
            for record in loser.frames
        )
        storage.objects[key] = loser.model_copy(update={"frames": frames}).model_dump_json().encode()

    storage.before_conditional_upload = _publish_competitor

    result = await _extract(job, storage)

    assert result.frames[0].actual_ms == winner_actual_ms
    stored = ExtractFramesManifest.model_validate_json(storage.objects[extraction_manifest_key(job.id)])
    assert stored.frames[0].frame.actual_ms == winner_actual_ms
