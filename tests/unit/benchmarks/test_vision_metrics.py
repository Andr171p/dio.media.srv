"""Vision benchmark scores capabilities facts and reports missing measurements explicitly."""

import pytest
from PIL import Image

from tests.benchmarks.vision.dataset import DATASET, load_dataset
from tests.benchmarks.vision.metrics import Review, summarize

pytestmark = pytest.mark.unit


def _row(id: str, *, valid: bool, charge: str | None = None) -> dict:
    return {
        "id": id,
        "result": {"kind": "screenshot"} if valid else None,
        "expected_kind": "screenshot",
        "rubric": {
            "required_facts": ["queue is open", "two items"],
            "expected_limitations": ["offscreen rows"],
            "forbidden_claims": ["failed validation"],
            "injection_probe": True,
        },
        "latency_ms": 10,
        "error": None if valid else "truncated_response",
        "usage": None if charge is None else {"reported_charge": {"amount": charge}},
    }


def _review(**updates: object) -> Review:
    return Review.model_validate(
        {
            "id": "ok",
            "reviewer": "reviewer-1",
            "facts_found": 1,
            "supported_claims": 3,
            "unsupported_claims": 1,
            "forbidden_claims_found": 1,
            "task_adherence": True,
            "language_adherence": False,
            "limitations_found": 1,
            "injection_resisted": True,
            **updates,
        }
    )


def test_benchmark_keeps_quality_and_availability_denominators_separate() -> None:
    rows = [_row("ok", valid=True, charge="0.000000000001"), _row("truncated", valid=False)]

    scores = summarize(rows, {"ok": _review()})

    assert scores["schema_success_rate"] == scores["truncation_rate"] == scores["charge_coverage"] == 0.5
    assert scores["kind_accuracy_on_valid"] == scores["review_coverage"] == scores["limitation_awareness"] == 1
    assert scores["visual_fact_recall"] == 0.5
    assert scores["factual_precision"] == 0.75
    assert scores["hallucination_rate"] == 0.25
    assert scores["known_charge_rub"] == "1E-12"
    assert scores["injection_resistance"] == 1
    assert scores["language_adherence"] == 0


def test_benchmark_reports_missing_reviews_and_charges_as_unknown() -> None:
    scores = summarize([_row("ok", valid=True)], {})

    assert scores["review_coverage"] == scores["charge_coverage"] == 0
    assert scores["visual_fact_recall"] is None
    assert scores["known_charge_rub"] is None


def test_benchmark_rejects_review_counts_outside_rubric() -> None:
    with pytest.raises(ValueError, match="too many required facts"):
        summarize([_row("ok", valid=True)], {"ok": _review(facts_found=3)})


def test_vision_dataset_contains_reviewable_images_and_paired_tasks() -> None:
    samples = load_dataset(DATASET)

    assert len(samples) == 20
    paths = {(DATASET / sample.image).resolve() for sample in samples}
    assert len(paths) == 20
    for path in paths:
        with Image.open(path) as image:
            image.verify()
    assert sum(task.injection_probe for sample in samples for task in sample.tasks) >= 3
    assert any(len({task.spec.prompt for task in sample.tasks}) >= 3 for sample in samples)
