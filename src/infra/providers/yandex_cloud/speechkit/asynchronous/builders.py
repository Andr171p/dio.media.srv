from collections import Counter
from collections.abc import Sequence

from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.transcription import Transcript, TranscriptionSpec, TranscriptSegment, TranscriptWord
from src.infra.providers.yandex_cloud.speechkit.consts import YANDEX_CLOUD_PROVIDER

from .dtos import Alternative, AlternativeUpdate, RecognitionEvent

type FinalKey = tuple[str | None, int]


def build_transcript(
    events: Sequence[RecognitionEvent],
    spec: TranscriptionSpec,
    *,
    duration_ms: int,
    operation_id: str,
) -> Transcript:
    finals, refinements = _index_events(events, operation_id=operation_id)

    segments: list[TranscriptSegment] = []
    languages: Counter[str] = Counter()

    for key in finals.keys() | refinements.keys():
        update = _select_update(key, finals, refinements, prefer_final=spec.word_timestamps)
        segment = _build_segment(key, update, spec, operation_id=operation_id)
        if segment is None:
            continue

        segments.append(segment)
        _accumulate_language(
            languages,
            alternative=update.alternatives[0],
            started_ms=segment.started_ms,
            ended_ms=segment.ended_ms,
        )

    segments.sort(
        key=lambda s: (
            s.started_ms is None,
            s.started_ms or 0,
            s.ended_ms or 0,
            s.id,
        ),
    )

    return Transcript(
        language=_detect_dominant_language(languages),
        duration_ms=duration_ms,
        segments=tuple(segments),
    )


def _index_events(
    events: Sequence[RecognitionEvent],
    *,
    operation_id: str,
) -> tuple[dict[FinalKey, AlternativeUpdate], dict[FinalKey, AlternativeUpdate]]:
    finals: dict[FinalKey, AlternativeUpdate] = {}
    refinements: dict[FinalKey, AlternativeUpdate] = {}

    for event in events:
        if event.final is not None:
            index = event.audio_cursors.final_index if event.audio_cursors is not None else None
            if index is None:
                raise _invalid_response(operation_id)

            channel = event.final.channel_tag or event.channel_tag
            finals[channel, index] = event.final

        refinement = event.final_refinement

        if refinement is not None and refinement.normalized_text is not None:
            normalized = refinement.normalized_text
            channel = normalized.channel_tag or event.channel_tag
            refinements[channel, refinement.final_index] = normalized

    return finals, refinements


def _select_update(
    key: FinalKey,
    finals: dict[FinalKey, AlternativeUpdate],
    refinements: dict[FinalKey, AlternativeUpdate],
    *,
    prefer_final: bool,
) -> AlternativeUpdate:
    # При word-level таймингах берём исходную гипотезу, чтобы сохранить
    # соответствие между словами и их границами по времени.
    return finals.get(key) or refinements[key] if prefer_final else refinements.get(key) or finals[key]


def _extract_words(
    alternative: Alternative,
    *,
    require_words: bool,
    operation_id: str,
) -> tuple[TranscriptWord, ...]:
    if require_words and not alternative.words:
        raise _invalid_response(operation_id)

    return tuple(
        TranscriptWord(text=word.text, started_ms=word.start_time_ms, ended_ms=word.end_time_ms)
        for word in alternative.words
        if word.text.strip()
    )


def _build_segment(
    key: FinalKey,
    update: AlternativeUpdate,
    spec: TranscriptionSpec,
    *,
    operation_id: str,
) -> TranscriptSegment | None:
    if not update.alternatives:
        return None

    alternative = update.alternatives[0]
    if not alternative.text.strip():
        return None

    channel, index = key
    if spec.diarization and channel is None:
        raise _invalid_response(operation_id)

    words = _extract_words(alternative, require_words=spec.word_timestamps, operation_id=operation_id)

    started_ms = alternative.start_time_ms
    ended_ms = alternative.end_time_ms

    if started_ms is None and words:
        started_ms = words[0].started_ms

    if ended_ms is None and words:
        ended_ms = words[-1].ended_ms

    return TranscriptSegment(
        id=f"{channel or 'default'}:{index}",
        speaker=channel if spec.diarization else None,
        text=alternative.text,
        started_ms=started_ms,
        ended_ms=ended_ms,
        confidence=None,
        words=words if spec.word_timestamps else None,
    )


def _accumulate_language(
    languages: Counter[str],
    *,
    alternative: Alternative,
    started_ms: int | None,
    ended_ms: int | None,
) -> None:
    if not alternative.languages:
        return

    detected = max(alternative.languages, key=lambda item: item.probability)
    weight = max(1, (ended_ms or 0) - (started_ms or 0))
    languages[detected.language_code] += weight


def _detect_dominant_language(languages: Counter[str]) -> str | None:
    if not languages:
        return None

    return min(languages, key=lambda code: (-languages[code], code))


def _invalid_response(operation_id: str) -> ProviderError:
    return ProviderError(YANDEX_CLOUD_PROVIDER, ProviderErrorType.INVALID_RESPONSE, request_id=operation_id)


__all__ = ["build_transcript"]
