"""Guarantees Usage validation and merge_usage accumulation semantics."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.application.inference.exceptions import InferenceUsageConflictError
from src.application.inference.usage import ReportedCharge, Usage, UsageMetric, merge_usage


@pytest.mark.unit
def test_merge_usage_with_none_incoming_returns_current() -> None:
    current = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(10)})

    merged = merge_usage(current, None)

    assert merged is current


@pytest.mark.unit
def test_merge_usage_none_current_returns_incoming_copy() -> None:
    incoming = Usage(metrics={UsageMetric.OUTPUT_TOKENS: Decimal(0)})

    merged = merge_usage(None, incoming)

    assert merged == incoming
    assert merged is not incoming


@pytest.mark.unit
def test_merge_usage_keeps_zero_tokens() -> None:
    current = Usage(metrics={UsageMetric.TOTAL_TOKENS: Decimal(0)})
    incoming = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(5)})

    merged = merge_usage(current, incoming)

    assert merged is not None
    assert merged.metrics[UsageMetric.TOTAL_TOKENS] == Decimal(0)
    assert merged.metrics[UsageMetric.INPUT_TOKENS] == Decimal(5)


@pytest.mark.unit
@pytest.mark.parametrize("bad_value", [Decimal("-1"), Decimal("nan")])
def test_usage_rejects_invalid_quantities(bad_value: Decimal) -> None:
    with pytest.raises(ValidationError):
        Usage(metrics={"custom": bad_value})


@pytest.mark.unit
def test_usage_accepts_reported_charge_decimal() -> None:
    usage = Usage(
        metrics={},
        reported_charge=ReportedCharge(amount=Decimal("1.25"), currency="USD"),
    )

    assert usage.reported_charge is not None
    assert usage.reported_charge.amount == Decimal("1.25")


@pytest.mark.unit
def test_merge_usage_same_metric_same_value_no_double_count() -> None:
    current = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(7)})
    incoming = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(7)})

    merged = merge_usage(current, incoming)

    assert merged is not None
    assert merged.metrics[UsageMetric.INPUT_TOKENS] == Decimal(7)


@pytest.mark.unit
def test_merge_usage_adds_extra_metrics() -> None:
    current = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(3)})
    incoming = Usage(metrics={UsageMetric.OUTPUT_TOKENS: Decimal(4)})

    merged = merge_usage(current, incoming)

    assert merged is not None
    assert merged.metrics[UsageMetric.INPUT_TOKENS] == Decimal(3)
    assert merged.metrics[UsageMetric.OUTPUT_TOKENS] == Decimal(4)


@pytest.mark.unit
def test_merge_usage_conflicts_on_changed_metric() -> None:
    current = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(1)})
    incoming = Usage(metrics={UsageMetric.INPUT_TOKENS: Decimal(2)})

    with pytest.raises(InferenceUsageConflictError):
        merge_usage(current, incoming)


@pytest.mark.unit
def test_merge_usage_reported_charge_none_when_only_one_side_set() -> None:
    current = Usage(metrics={})
    incoming = Usage(
        metrics={},
        reported_charge=ReportedCharge(amount=Decimal("0"), currency="EUR"),
    )

    merged = merge_usage(current, incoming)

    assert merged is not None
    assert merged.reported_charge == incoming.reported_charge
