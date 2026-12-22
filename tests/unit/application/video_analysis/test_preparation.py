"""Гарантии ``prepare_video``: идемпотентная публикация checkpoint, CAS-гонка, деградация BEST_EFFORT.

Провал означает повторное декодирование и повторный платный inference при retry activity,
публикацию manifest, ссылающегося на несуществующие или чужие кадры/аудио, молчаливую потерю
модальности в STRICT или падение BEST_EFFORT вместо явного gap.
"""

from typing import Any

import asyncio
import hashlib
import wave
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import pytest
from ddf.application.storage import AsyncReadable

from src.application.audio.dtos import AudioInfo
from src.application.audio.synchronization import SYNCHRONIZED_CHANNELS, SYNCHRONIZED_SAMPLE_RATE, AudioSlice
from src.application.images.dtos import PreparedImage
from src.application.ocr.dtos import OcrSpec
from src.application.processing.exceptions import ProcessingNotRunningError
from src.application.transcription.dtos import TranscriptionSpec
from src.application.video.decoder import FrameCandidate
from src.application.video.dtos import FrameSignature, SamplingPolicy
from src.application.video.exceptions import UnsupportedVideoError
from src.application.video.preparation import CandidatesSelector, LocalPreparedFrames
from src.application.video.probe import AudioStream, VideoInfo, VideoStream
from src.application.video.types import FrameSelectionReason
from src.application.video_analysis.config import VideoAnalysisConfig
from src.application.video_analysis.dtos import AnalysisGap, PreparedVideoManifest, TimeRange, VideoAnalysisSpec
from src.application.video_analysis.exceptions import PreparationConflictError
from src.application.video_analysis.keys import preparation_manifest_key, prepared_audio_key, prepared_frame_key
from src.application.video_analysis.preparation import prepare_video
from src.application.video_analysis.types import VideoFailurePolicy
from src.application.vision.dtos import VisionSpec
from src.domain.processing import ProcessingJob, ProcessingStatus
from tests.support.fakes.storage import FakeObjectStorage
from tests.support.vision import build_vision_png

pytestmark = pytest.mark.unit

_SOURCE_KEY = "assets/demo.mp4"
_DURATION_MS = 4_000
_FRAME_HEIGHT = 36
_CANDIDATES_MS = (0, 1_000, 2_000, 3_000)

_VIDEO_STREAM = VideoStream(
    index=0,
    codec="h264",
    width=64,
    height=_FRAME_HEIGHT,
    average_fps=Fraction(25),
    start_us=0,
    duration_us=_DURATION_MS * 1_000,
    is_default=True,
)
_AUDIO_STREAM = AudioStream(
    index=1,
    codec="aac",
    sample_rate=48_000,
    channels=2,
    start_us=0,
    duration_us=_DURATION_MS * 1_000,
    is_default=True,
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
    def __init__(self, info: VideoInfo) -> None:
        self.info = info
        self.calls = 0

    async def probe(self, source: Path) -> VideoInfo:
        del source
        self.calls += 1
        return self.info


class _ScriptedDecoder:
    """Отдаёт кандидатов с заданными timestamps, попадающими в запрошенный диапазон."""

    def __init__(self, timestamps: Sequence[int]) -> None:
        self.timestamps = tuple(timestamps)
        self.calls = 0

    @contextmanager
    def candidates(
        self,
        source: Path,
        *,
        stream_index: int,
        origin_us: int,
        start_ms: int,
        end_ms: int | None,
        interval_ms: int,
        thumbnail_side: int,
        cancelled: Callable[[], bool] | None = None,
    ) -> Iterator[Iterator[FrameCandidate]]:
        del source, stream_index, origin_us, interval_ms, thumbnail_side, cancelled
        self.calls += 1
        yield (self._candidate(ts) for ts in self.timestamps if start_ms <= ts and (end_ms is None or ts < end_ms))

    @staticmethod
    def _candidate(timestamp_ms: int) -> FrameCandidate:
        width = 64 + timestamp_ms // 1_000
        content = build_vision_png(width, _FRAME_HEIGHT)
        signature = FrameSignature(
            width=2,
            height=2,
            source_width=width,
            source_height=_FRAME_HEIGHT,
            rgb=bytes(12),
        )
        return FrameCandidate(
            timestamp_ms=timestamp_ms,
            signature=signature,
            materialize=lambda: PreparedImage(
                content=content,
                mime_type="image/png",
                width=width,
                height=_FRAME_HEIGHT,
            ),
        )


class _WavExtractor:
    """Пишет WAV ровно на длительность slice в синхронизированном формате."""

    def __init__(self) -> None:
        self.slices: list[AudioSlice] = []

    async def extract_synchronized(
        self,
        source: Path,
        target: Path,
        *,
        audio_slice: AudioSlice,
        max_output_bytes: int,
    ) -> AudioInfo:
        del source, max_output_bytes
        self.slices.append(audio_slice)
        with wave.open(str(target), "wb") as file:
            file.setnchannels(SYNCHRONIZED_CHANNELS)
            file.setsampwidth(2)
            file.setframerate(SYNCHRONIZED_SAMPLE_RATE)
            file.writeframes(bytes(audio_slice.sample_count * 2))

        return AudioInfo(
            duration_ms=audio_slice.duration_ms,
            sample_rate=SYNCHRONIZED_SAMPLE_RATE,
            channels=SYNCHRONIZED_CHANNELS,
        )


def _accept_every_candidate(policy: SamplingPolicy) -> CandidatesSelector:
    del policy
    selected = 0

    def _select(candidate: FrameCandidate, needs_coverage: bool) -> str:
        nonlocal selected
        selected += 1
        return FrameSelectionReason.INITIAL if selected == 1 else FrameSelectionReason.PERIODIC

    return _select


async def _run_in_thread(work: Callable[[Callable[[], bool]], LocalPreparedFrames]) -> LocalPreparedFrames:
    return await asyncio.to_thread(work, lambda: False)


@dataclass
class _Workers:
    prober: _SpyProber
    decoder: _ScriptedDecoder = field(default_factory=lambda: _ScriptedDecoder(_CANDIDATES_MS))
    extractor: _WavExtractor = field(default_factory=_WavExtractor)

    async def prepare(self, job: ProcessingJob, storage: _WorkspaceStorage) -> PreparedVideoManifest:
        return await prepare_video(
            job,
            source_key=_SOURCE_KEY,
            source_version_id=storage.versions[_SOURCE_KEY],
            storage=storage,
            prober=self.prober,
            decoder=self.decoder,
            audio_extractor=self.extractor,
            selector_factory=_accept_every_candidate,
            run_frames=_run_in_thread,
            config=VideoAnalysisConfig(),
        )


def _workers(*, audio: bool = True, timestamps: Sequence[int] = _CANDIDATES_MS) -> _Workers:
    info = VideoInfo(
        formats=("mov", "mp4"),
        origin_us=0,
        duration_ms=_DURATION_MS,
        video_streams=(_VIDEO_STREAM,),
        audio_streams=(_AUDIO_STREAM,) if audio else (),
    )
    return _Workers(prober=_SpyProber(info), decoder=_ScriptedDecoder(timestamps))


def _spec(policy: VideoFailurePolicy = VideoFailurePolicy.STRICT, **overrides: Any) -> VideoAnalysisSpec:
    return VideoAnalysisSpec(
        transcription=TranscriptionSpec(),
        ocr=OcrSpec(),
        vision=VisionSpec(),
        failure_policy=policy,
        **overrides,
    )


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def storage() -> _WorkspaceStorage:
    storage = _WorkspaceStorage()
    storage.objects[_SOURCE_KEY] = b"fake-mp4-container"
    storage.versions[_SOURCE_KEY] = "v-source"
    return storage


async def test_returns_published_manifest_without_reprocessing_when_manifest_exists(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    published = await _workers().prepare(job, storage)
    retry = _workers()
    storage.downloaded_keys.clear()

    manifest = await retry.prepare(job, storage)

    assert manifest == published
    assert retry.prober.calls == 0
    assert retry.decoder.calls == 0
    assert retry.extractor.slices == []
    assert storage.downloaded_keys == [preparation_manifest_key(job.id)]


async def test_rejects_published_manifest_without_reprocessing_when_it_belongs_to_other_fingerprint(
    make_video_job: JobFactory,
    make_manifest: Callable[..., PreparedVideoManifest],
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    foreign = make_manifest(job, source_key=_SOURCE_KEY, source_version_id=storage.versions[_SOURCE_KEY]).model_copy(
        update={"fingerprint": "foreign-fingerprint"},
    )
    storage.objects[preparation_manifest_key(job.id)] = foreign.model_dump_json().encode()
    workers = _workers()

    with pytest.raises(PreparationConflictError, match="identity mismatch"):
        await workers.prepare(job, storage)

    assert workers.prober.calls == 0
    assert _SOURCE_KEY not in storage.downloaded_keys


async def test_rejects_published_manifest_when_it_is_not_valid_json(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    storage.objects[preparation_manifest_key(job.id)] = b"{truncated"
    workers = _workers()

    with pytest.raises(PreparationConflictError, match="Invalid published preparation manifest"):
        await workers.prepare(job, storage)

    assert workers.prober.calls == 0


async def test_returns_competitor_manifest_when_conditional_publish_loses_race(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    winner_generation_id = uuid4()

    def _publish_competitor(key: str, content: bytes) -> None:
        loser = PreparedVideoManifest.model_validate_json(content)
        storage.objects[key] = (
            loser.model_copy(update={"generation_id": winner_generation_id}).model_dump_json().encode()
        )

    storage.before_conditional_upload = _publish_competitor

    manifest = await _workers().prepare(job, storage)

    assert manifest.generation_id == winner_generation_id
    assert storage.objects[preparation_manifest_key(job.id)] == manifest.model_dump_json().encode()


async def test_rejects_competitor_manifest_when_it_conflicts_with_job(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())

    def _publish_foreign(key: str, content: bytes) -> None:
        loser = PreparedVideoManifest.model_validate_json(content)
        foreign = loser.model_copy(update={"generation_id": uuid4(), "fingerprint": "foreign-fingerprint"})
        storage.objects[key] = foreign.model_dump_json().encode()

    storage.before_conditional_upload = _publish_foreign

    with pytest.raises(PreparationConflictError, match="identity mismatch"):
        await _workers().prepare(job, storage)


async def test_strict_preparation_fails_when_video_has_no_audio_stream(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    workers = _workers(audio=False)

    with pytest.raises(UnsupportedVideoError, match="No usable audio stream"):
        await workers.prepare(job, storage)

    assert preparation_manifest_key(job.id) not in storage.objects


async def test_best_effort_preparation_records_transcription_gap_when_video_has_no_audio_stream(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec(VideoFailurePolicy.BEST_EFFORT))
    workers = _workers(audio=False)

    manifest = await workers.prepare(job, storage)

    assert manifest.gaps == (
        AnalysisGap(start_ms=0, end_ms=_DURATION_MS, capability="transcription", reason="missing_audio_stream"),
    )
    assert manifest.audio_object_key is None
    assert workers.extractor.slices == []
    assert len(manifest.frames) == len(_CANDIDATES_MS)
    assert all(frame.object_key in storage.objects for frame in manifest.frames)


async def test_frames_are_uploaded_under_generation_keys_with_matching_digests(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())

    manifest = await _workers().prepare(job, storage)

    assert [frame.timestamp_ms for frame in manifest.frames] == list(_CANDIDATES_MS)
    for frame in manifest.frames:
        stored = storage.objects[frame.object_key]
        assert frame.object_key == prepared_frame_key(job.id, manifest.generation_id, frame.index)
        assert storage.content_types[frame.object_key] == "image/png"
        assert (frame.sha256, frame.size_bytes) == (_sha256(stored), len(stored))
        assert (frame.width, frame.height) == (64 + frame.timestamp_ms // 1_000, _FRAME_HEIGHT)


async def test_synchronized_audio_is_uploaded_under_generation_key_with_matching_digest(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())

    manifest = await _workers().prepare(job, storage)

    assert manifest.audio_object_key == prepared_audio_key(job.id, manifest.generation_id)
    stored = storage.objects[manifest.audio_object_key]
    assert storage.content_types[manifest.audio_object_key] == "audio/wav"
    assert (manifest.audio_sha256, manifest.audio_size_bytes) == (_sha256(stored), len(stored))
    assert (manifest.audio_stream_index, manifest.audio_start_ms) == (_AUDIO_STREAM.index, 0)


async def test_manifest_is_published_at_canonical_key(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())

    manifest = await _workers().prepare(job, storage)

    stored = PreparedVideoManifest.model_validate_json(storage.objects[preparation_manifest_key(job.id)])
    assert stored == manifest
    assert (manifest.video_stream_index, manifest.gaps) == (_VIDEO_STREAM.index, ())


async def test_requested_time_range_bounds_frames_and_audio_slice(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec(time_range=TimeRange(start_ms=1_000, end_ms=3_000)))
    workers = _workers()

    manifest = await workers.prepare(job, storage)

    assert manifest.processed_range == TimeRange(start_ms=1_000, end_ms=3_000)
    assert [frame.timestamp_ms for frame in manifest.frames] == [1_000, 2_000]
    assert [(s.start_ms, s.end_ms) for s in workers.extractor.slices] == [(1_000, 3_000)]
    assert manifest.audio_start_ms == 1_000


async def test_best_effort_preparation_records_visual_gaps_when_range_has_no_frames(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec(VideoFailurePolicy.BEST_EFFORT))

    manifest = await _workers(timestamps=()).prepare(job, storage)

    assert manifest.frames == ()
    assert {(gap.capability, gap.reason) for gap in manifest.gaps} == {
        ("ocr", "no_visual_frames"),
        ("vision", "no_visual_frames"),
    }
    assert all((gap.start_ms, gap.end_ms) == (0, _DURATION_MS) for gap in manifest.gaps)
    assert manifest.audio_object_key is not None


async def test_strict_preparation_fails_when_range_has_no_frames(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec())
    workers = _workers(timestamps=())

    with pytest.raises(UnsupportedVideoError, match="No capabilities frames"):
        await workers.prepare(job, storage)

    assert workers.extractor.slices == []
    assert preparation_manifest_key(job.id) not in storage.objects


async def test_preparation_is_refused_when_job_is_not_running(
    make_video_job: JobFactory,
    storage: _WorkspaceStorage,
) -> None:
    job = make_video_job(_spec(), status=ProcessingStatus.PENDING)
    workers = _workers()

    with pytest.raises(ProcessingNotRunningError):
        await workers.prepare(job, storage)

    assert workers.prober.calls == 0
    assert storage.downloaded_keys == []
