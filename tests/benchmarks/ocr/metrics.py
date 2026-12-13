"""Метрики качества OCR: CER/WER и exact identifier match."""

from __future__ import annotations

import re
from dataclasses import dataclass


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)

    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def character_error_rate(reference: str, hypothesis: str) -> float:
    ref = _normalize(reference)
    hyp = _normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return levenshtein(ref, hyp) / len(ref)


def word_error_rate_tokens(reference: str, hypothesis: str) -> float:
    ref = _normalize(reference).split()
    hyp = _normalize(hypothesis).split()
    if not ref:
        return 0.0 if not hyp else 1.0

    prev = list(range(len(hyp) + 1))
    for i, ra in enumerate(ref, start=1):
        curr = [i]
        for j, hb in enumerate(hyp, start=1):
            cost = 0 if ra == hb else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1] / len(ref)


def exact_identifier_match(identifiers: list[str], hypothesis: str) -> float:
    if not identifiers:
        return 1.0
    hits = sum(1 for item in identifiers if item in hypothesis)
    return hits / len(identifiers)


@dataclass(frozen=True)
class SampleMetrics:
    sample_id: str
    category: str
    provider: str
    cer: float
    wer: float
    identifier_recall: float
    elapsed_ms: float
    empty_false_positive: bool
    failed: bool
    text: str


def summarize(rows: list[SampleMetrics]) -> dict[str, object]:
    ok = [row for row in rows if not row.failed]
    by_category: dict[str, list[SampleMetrics]] = {}
    for row in ok:
        by_category.setdefault(row.category, []).append(row)

    def _avg(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    return {
        "samples": len(rows),
        "failed": sum(1 for row in rows if row.failed),
        "cer_mean": _avg([row.cer for row in ok]),
        "wer_mean": _avg([row.wer for row in ok]),
        "identifier_recall_mean": _avg([row.identifier_recall for row in ok]),
        "latency_ms_p50": sorted(row.elapsed_ms for row in ok)[len(ok) // 2] if ok else 0.0,
        "empty_false_positive_rate": _avg([1.0 if row.empty_false_positive else 0.0 for row in ok]),
        "by_category": {
            category: {
                "n": len(items),
                "cer_mean": _avg([item.cer for item in items]),
                "wer_mean": _avg([item.wer for item in items]),
                "identifier_recall_mean": _avg([item.identifier_recall for item in items]),
            }
            for category, items in by_category.items()
        },
    }


__all__ = [
    "SampleMetrics",
    "character_error_rate",
    "exact_identifier_match",
    "summarize",
    "word_error_rate_tokens",
]
