from collections.abc import Iterator, Sequence
from decimal import Decimal

from src.application.transcription import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord

from .dtos import Segment, TranscriptionPayload, Word


def _to_ms(seconds: Decimal) -> int:
    return round(seconds * 1000)


def _build_word(word: Word) -> TranscriptWord:
    if word.end < word.start:
        raise ValueError("Invalid word interval")

    return TranscriptWord(
        text=word.text,
        started_ms=_to_ms(word.start),
        ended_ms=_to_ms(word.end),
        confidence=word.confidence,
    )


def _group_words(
    words: Sequence[Word],
    *,
    diarization: bool,
    max_gap: Decimal = Decimal("1.0"),
    max_duration: Decimal = Decimal("30.0"),
) -> Iterator[tuple[Word, ...]]:
    group: list[Word] = []

    for word in words:
        if not word.text.strip():
            continue

        if word.end < word.start:
            raise ValueError("Invalid word interval")

        if group:
            previous = group[-1]
            first = group[0]

            speaker_changed = diarization and previous.speaker_id != word.speaker_id

            if speaker_changed or word.start - previous.end > max_gap or word.end - first.start > max_duration:
                yield tuple(group)
                group = []

        group.append(word)

    if group:
        yield tuple(group)


def _join_words(words: Sequence[Word]) -> str:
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


def _resolve_group_texts(text: str, groups: Sequence[Sequence[Word]]) -> tuple[str, ...]:
    starts: list[int] = []
    cursor = 0

    for group in groups:
        for index, word in enumerate(group):
            token = word.text.strip()
            position = text.find(token, cursor)

            if position == -1:
                return tuple(_join_words(group) for group in groups)

            if index == 0:
                starts.append(position)

            cursor = position + len(token)

    if not starts:
        return ()

    starts[0] = 0
    ends = (*starts[1:], len(text))

    return tuple(text[start:end].strip() for start, end in zip(starts, ends, strict=True))


def _build_word_segments(payload: TranscriptionPayload, spec: TranscriptionSpec) -> tuple[TranscriptSegment, ...]:
    groups = tuple(_group_words(payload.words, diarization=spec.diarization))
    texts = _resolve_group_texts(payload.text, groups)

    return tuple(
        TranscriptSegment(
            id=str(index),
            speaker=group[0].speaker_id if spec.diarization else None,
            text=text,
            started_ms=_to_ms(group[0].start),
            ended_ms=_to_ms(max(word.end for word in group)),
            words=tuple(_build_word(word) for word in group) if spec.word_timestamps else None,
        )
        for index, (group, text) in enumerate(zip(groups, texts, strict=True))
        if text
    )


def _build_segment(segment: Segment, spec: TranscriptionSpec, *, index: int) -> TranscriptSegment:
    if segment.end < segment.start:
        raise ValueError("Invalid segment interval")

    return TranscriptSegment(
        id=str(index),
        speaker=str(segment.speaker) if spec.diarization and segment.speaker is not None else None,
        text=segment.text.strip(),
        started_ms=_to_ms(segment.start),
        ended_ms=_to_ms(segment.end),
        words=(
            tuple(_build_word(word) for word in segment.words if word.text.strip())
            if spec.word_timestamps
            else None
        ),
    )


def build_transcript(payload: TranscriptionPayload, spec: TranscriptionSpec, duration_ms: int) -> Transcript:
    if duration_ms <= 0:
        raise ValueError("Invalid audio duration")

    has_word_speakers = any(word.speaker_id is not None for word in payload.words)
    has_segment_speakers = any(segment.speaker is not None for segment in payload.segments)

    has_nested_words = (
            bool(payload.segments) and all(segment.words for segment in payload.segments if segment.text.strip())
    )

    if spec.diarization and has_word_speakers:
        # Scribe: speaker labels находятся в words.
        segments = _build_word_segments(payload, spec)

    elif spec.diarization and has_segment_speakers:
        # Провайдер уже сформировал speaker segments.
        segments = tuple(
            _build_segment(segment, spec, index=index)
            for index, segment in enumerate(payload.segments)
            if segment.text.strip()
        )

    elif spec.word_timestamps and payload.words and not has_nested_words:
        # Word timestamps находятся на верхнем уровне.
        segments = _build_word_segments(payload, spec)

    elif payload.segments:
        segments = tuple(
            _build_segment(segment, spec, index=index)
            for index, segment in enumerate(payload.segments)
            if segment.text.strip()
        )

    elif payload.text.strip():
        # Обычный JSON response без timestamps.
        segments = (TranscriptSegment(id="0", speaker=None, text=payload.text.strip()),)

    else:
        segments = ()

    if spec.word_timestamps and any(not segment.words for segment in segments):
        raise ValueError("Provider did not return requested word timestamps")

    if spec.diarization and segments and not any(segment.speaker is not None for segment in segments):
        raise ValueError("Provider did not return requested speaker labels")

    if payload.text.strip() and not segments:
        raise ValueError("Recognition text was lost during mapping")

    return Transcript(language=payload.language or spec.language, duration_ms=duration_ms, segments=segments)


__all__ = ["build_transcript"]
