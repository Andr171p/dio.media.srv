from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from src.application.audio import AudioChunk

from .dtos import (
    ChunkSpeakerOverlap,
    SpeakerScope,
    Transcript,
    TranscriptionSpec,
    TranscriptSegment,
    TranscriptWord,
)
from .speaker_overlap import compute_chunk_speaker_overlaps


@dataclass(frozen=True, slots=True)
class _PreparedChunkTranscript:
    chunk: AudioChunk
    segments: tuple[TranscriptSegment, ...]


def validate_chunks(chunks: Sequence[AudioChunk], duration_ms: int) -> None:
    expected_start = 0

    if not chunks or duration_ms <= 0:
        raise ValueError("Invalid chunk manifest")

    for index, chunk in enumerate(chunks):
        if chunk.index != index:
            raise ValueError("Unexpected chunk index")

        if chunk.accepted_start_ms != expected_start:
            raise ValueError("Non-contiguous accepted ranges")

        if not (0 <= chunk.start_ms <= chunk.accepted_start_ms < chunk.accepted_end_ms <= chunk.end_ms <= duration_ms):
            raise ValueError("Invalid chunk boundaries")

        expected_start = chunk.accepted_end_ms

    if expected_start != duration_ms:
        raise ValueError("Incomplete audio coverage")


def _shift_timestamp(timestamp: int | None, offset: int) -> int | None:
    return timestamp + offset if timestamp is not None else None


def _shift_word(word: TranscriptWord, offset: int) -> TranscriptWord:
    return word.model_copy(update={"started_ms": word.started_ms + offset, "ended_ms": word.ended_ms + offset})


def _shift_segment(segment: TranscriptSegment, chunk: AudioChunk, *, namespace_speakers: bool) -> TranscriptSegment:
    speaker = segment.speaker

    if speaker is not None and namespace_speakers:
        speaker = f"{chunk.index}:{speaker}"

    return segment.model_copy(
        update={
            "id": f"{chunk.index}:{segment.id}",
            "speaker": speaker,
            "started_ms": _shift_timestamp(segment.started_ms, chunk.start_ms),
            "ended_ms": _shift_timestamp(segment.ended_ms, chunk.start_ms),
            "words": (
                tuple(_shift_word(word, chunk.start_ms) for word in segment.words)
                if segment.words is not None
                else None
            ),
        },
    )


def _join_words(words: Sequence[TranscriptWord]) -> str:
    """Реконструкция текста."""

    parts: list[str] = []

    for word in words:
        text = word.text.strip()

        if not text:
            continue

        if not parts or text[0] in ".,!?;:%…)]}" or parts[-1][-1] in "([{":
            parts.append(text)
        else:
            parts.append(f" {text}")

    return "".join(parts)


def _accept_word(word: TranscriptWord, chunk: AudioChunk, *, duration_ms: int) -> bool:
    midpoint = (word.started_ms + word.ended_ms) // 2

    if midpoint == duration_ms and chunk.accepted_end_ms == duration_ms:
        return True

    return chunk.accepted_start_ms <= midpoint < chunk.accepted_end_ms


def _trim_segment(segment: TranscriptSegment, chunk: AudioChunk, *, duration_ms: int) -> TranscriptSegment | None:
    if not segment.words:
        raise ValueError("Word timestamps are required for overlap merging")

    accepted = tuple(word for word in segment.words if _accept_word(word, chunk, duration_ms=duration_ms))

    if not accepted:
        return None

    if accepted == segment.words:
        return segment

    text = _join_words(accepted)

    if not text:
        return None

    return segment.model_copy(
        update={
            "text": text,
            "started_ms": min(word.started_ms for word in accepted),
            "ended_ms": max(word.ended_ms for word in accepted),
            "words": accepted,
            "confidence": None,
        },
    )


def _validate_segment(segment: TranscriptSegment, *, duration_ms: int) -> None:
    """Проверяет, чтобы ошибки нормализации ответа от провайдера
    не попадали в опубликованные транскрипции.
    """

    start = segment.started_ms
    end = segment.ended_ms

    if (start is None) != (end is None):
        raise ValueError("Incomplete segment timestamps")

    if start is not None and end is not None and not 0 <= start <= end <= duration_ms:
        raise ValueError("Invalid segment interval")

    for word in segment.words or ():
        if not 0 <= word.started_ms <= word.ended_ms <= duration_ms:
            raise ValueError("Invalid word interval")


def _apply_global_offset(segment: TranscriptSegment, offset_ms: int) -> TranscriptSegment:
    if offset_ms == 0:
        return segment

    return segment.model_copy(
        update={
            "started_ms": _shift_timestamp(segment.started_ms, offset_ms),
            "ended_ms": _shift_timestamp(segment.ended_ms, offset_ms),
            "words": (
                tuple(_shift_word(word, offset_ms) for word in segment.words) if segment.words is not None else None
            ),
        },
    )


def _chunk_has_overlap(chunk: AudioChunk) -> bool:
    return chunk.start_ms < chunk.accepted_start_ms or chunk.end_ms > chunk.accepted_end_ms


def _prepare_chunk_transcript(
    chunk: AudioChunk,
    transcript: Transcript,
    *,
    namespace_speakers: bool,
) -> _PreparedChunkTranscript:
    if transcript.duration_ms != chunk.end_ms - chunk.start_ms:
        raise ValueError("Transcript duration mismatch")

    segments: list[TranscriptSegment] = []

    for segment in transcript.segments:
        _validate_segment(segment, duration_ms=transcript.duration_ms)
        segments.append(_shift_segment(segment, chunk, namespace_speakers=namespace_speakers))

    return _PreparedChunkTranscript(chunk=chunk, segments=tuple(segments))


def _finalize_chunk_segments(
    prepared: _PreparedChunkTranscript,
    *,
    spec: TranscriptionSpec,
    duration_ms: int,
    offset_ms: int,
) -> list[TranscriptSegment]:
    segments: list[TranscriptSegment] = []
    has_overlap = _chunk_has_overlap(prepared.chunk)

    for segment in prepared.segments:
        current = segment

        if has_overlap:
            trimmed = _trim_segment(current, prepared.chunk, duration_ms=duration_ms)
            if trimmed is None:
                continue
            current = trimmed

        if not spec.word_timestamps:
            current = current.model_copy(update={"words": None})

        elif not current.words:
            raise ValueError("Requested word timestamps are unavailable")

        if not spec.diarization and current.speaker is not None:
            current = current.model_copy(update={"speaker": None})

        segments.append(_apply_global_offset(current, offset_ms))

    return segments


def _speaker_overlaps_for_merge(
    prepared: Sequence[_PreparedChunkTranscript],
    *,
    spec: TranscriptionSpec,
    offset_ms: int,
) -> tuple[ChunkSpeakerOverlap, ...]:
    if not spec.diarization or len(prepared) <= 1:
        return ()

    return compute_chunk_speaker_overlaps(
        tuple((item.chunk, item.segments) for item in prepared),
        offset_ms=offset_ms,
    )


def merge_chunk_transcripts(
    transcripts: Sequence[tuple[AudioChunk, Transcript]],
    *,
    spec: TranscriptionSpec,
    duration_ms: int,
    offset_ms: int = 0,
) -> Transcript:
    if offset_ms < 0:
        raise ValueError("Audio offset cannot be negative")

    ordered = sorted(transcripts, key=lambda item: item[0].index)

    validate_chunks([chunk for chunk, _ in ordered], duration_ms)

    languages: Counter[str] = Counter()
    multiple_chunks = len(ordered) > 1
    prepared: list[_PreparedChunkTranscript] = []

    for chunk, transcript in ordered:
        prepared.append(
            _prepare_chunk_transcript(chunk, transcript, namespace_speakers=multiple_chunks),
        )

        if transcript.language is not None:
            languages[transcript.language] += chunk.accepted_end_ms - chunk.accepted_start_ms

    speaker_overlaps = _speaker_overlaps_for_merge(prepared, spec=spec, offset_ms=offset_ms)

    segments: list[TranscriptSegment] = []

    for item in prepared:
        segments.extend(
            _finalize_chunk_segments(item, spec=spec, duration_ms=duration_ms, offset_ms=offset_ms),
        )

    language = min(languages, key=lambda code: (-languages[code], code)) if languages else spec.language

    speaker_scope: SpeakerScope | None = None

    if spec.diarization:
        speaker_scope = "chunk" if multiple_chunks else "recording"

    return Transcript(
        language=language,
        duration_ms=duration_ms,
        segments=tuple(segments),
        speaker_scope=speaker_scope,
        speaker_overlaps=speaker_overlaps,
    )


__all__ = ["merge_chunk_transcripts", "validate_chunks"]
