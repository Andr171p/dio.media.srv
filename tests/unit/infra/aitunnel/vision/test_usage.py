"""AI Tunnel usage preserves consumption, missing metrics and reported RUB precision."""

from decimal import Decimal

import pytest

from src.application.inference import ReportedCharge, UsageMetric
from src.infra.providers.aitunnel.vision.builders import map_usage
from src.infra.providers.aitunnel.vision.dtos import ChatCompletionUsage

pytestmark = pytest.mark.unit


def test_token_details_do_not_inflate_totals() -> None:
    payload = ChatCompletionUsage.model_validate(
        {
            "prompt_tokens": 12,
            "completion_tokens": 8,
            "total_tokens": 20,
            "prompt_tokens_details": {"cached_tokens": 5},
            "completion_tokens_details": {"reasoning_tokens": 3},
        }
    )

    usage = map_usage(payload, headers={})

    assert usage.metrics == {
        UsageMetric.INPUT_IMAGES: 1,
        UsageMetric.INPUT_TOKENS: 12,
        UsageMetric.OUTPUT_TOKENS: 8,
        UsageMetric.TOTAL_TOKENS: 20,
        UsageMetric.CACHED_INPUT_TOKENS: 5,
        UsageMetric.REASONING_TOKENS: 3,
    }


def test_missing_tokens_differ_from_reported_zero() -> None:
    usage = map_usage(ChatCompletionUsage(prompt_tokens=0), headers={})

    assert usage.metrics == {UsageMetric.INPUT_IMAGES: 1, UsageMetric.INPUT_TOKENS: 0}
    assert usage.reported_charge is None


@pytest.mark.parametrize(
    ("body", "headers", "amount"),
    [
        ({"cost_rub": "0.001234567890123456789", "cost": "2"}, {"cost-rub": "3"}, "0.001234567890123456789"),
        ({"cost": "2.34"}, {"cost-rub": "3"}, "2.34"),
        ({}, {"cost-rub": "0.0085"}, "0.0085"),
        ({"cost_rub": "0"}, {"cost-rub": "3"}, "0"),
        ({"cost_rub": "0"}, {"x-aitunnel-cost-pending": "true", "cost-rub": "3"}, None),
    ],
    ids=["rub-body", "fallback-body", "header", "zero", "pending"],
)
def test_reported_charge_uses_provider_precedence_and_exact_decimal(
    body: dict[str, str],
    headers: dict[str, str],
    amount: str | None,
) -> None:
    usage = map_usage(ChatCompletionUsage.model_validate(body), headers=headers)

    expected = None if amount is None else ReportedCharge(amount=Decimal(amount), currency="RUB")
    assert usage.reported_charge == expected


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        ({"cost_rub": "-0.01", "cost": "2"}, {"cost-rub": "3"}),
        ({"cost": "NaN"}, {}),
        ({"cost_rub": {"amount": 1}}, {}),
        ({"cost_rub": True}, {}),
        ({}, {"cost-rub": "Infinity"}),
        ({}, {"cost-rub": "invalid"}),
    ],
    ids=["negative-with-fallbacks", "nan", "object", "boolean", "infinity-header", "invalid-header"],
)
def test_invalid_reported_charge_preserves_token_metrics(
    body: dict[str, object],
    headers: dict[str, str],
) -> None:
    usage = map_usage(ChatCompletionUsage.model_validate({"prompt_tokens": 13, **body}), headers=headers)

    assert usage.metrics == {UsageMetric.INPUT_IMAGES: 1, UsageMetric.INPUT_TOKENS: 13}
    assert usage.reported_charge is None
