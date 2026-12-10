"""Guarantees stable, order-independent processing job fingerprints."""

from __future__ import annotations

from uuid import UUID

import pytest

from src.application.processing.fingerprints import build_fingerprint


_GOLDEN_ASSET_ID = UUID("11111111-1111-1111-1111-111111111111")
_GOLDEN_SHA256 = "49b23b78d66e6f60eb3750f3d4565cc6835cc0853ca854b7376f37d19ac4c907"


def _base_kwargs() -> dict:
    return {
        "asset_id": _GOLDEN_ASSET_ID,
        "operation": "golden",
        "schema_version": 1,
        "processor_version": "1",
        "result_version": 1,
        "spec": {"a": 1, "b": 2},
        "execution": {"nested": {"y": 2, "z": 1}},
    }


@pytest.mark.unit
def test_build_fingerprint_is_key_order_independent_in_spec() -> None:
    fp_a = build_fingerprint(**{**_base_kwargs(), "spec": {"b": 2, "a": 1}})
    fp_b = build_fingerprint(**{**_base_kwargs(), "spec": {"a": 1, "b": 2}})

    assert fp_a == fp_b


@pytest.mark.unit
def test_golden_vector_sha256() -> None:
    assert build_fingerprint(**_base_kwargs()) == _GOLDEN_SHA256


@pytest.mark.unit
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("asset_id", UUID("22222222-2222-2222-2222-222222222222")),
        ("operation", "other-op"),
        ("schema_version", 2),
        ("processor_version", "2"),
        ("result_version", 2),
    ],
)
def test_fingerprint_changes_when_top_level_field_differs(field: str, value: object) -> None:
    baseline = build_fingerprint(**_base_kwargs())
    kwargs = {**_base_kwargs(), field: value}

    assert build_fingerprint(**kwargs) != baseline


@pytest.mark.unit
def test_fingerprint_changes_when_execution_nested_field_differs() -> None:
    baseline = build_fingerprint(**_base_kwargs())
    kwargs = _base_kwargs()
    kwargs["execution"] = {"nested": {"y": 2, "z": 99}}
    mutated = build_fingerprint(**kwargs)

    assert mutated != baseline