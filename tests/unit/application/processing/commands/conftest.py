"""Shared fixtures for processing application command tests."""

from __future__ import annotations

import pytest

from src.application.processing.config import ProcessingConfig
from src.application.processing.dtos import ProcessingSpec
from src.application.processing.operations import register_operation
from tests.support.operations import clear_operations

TEST_OPERATION = "unit_test_op"


class UnitTestSpec(ProcessingSpec):
    tag: str = "default"


@pytest.fixture
def test_operation() -> str:
    clear_operations()

    @register_operation(
        TEST_OPERATION,
        UnitTestSpec,
        schema_version=1,
        processor_version="1",
        result_version=1,
    )
    def _prepare(_asset, spec: UnitTestSpec) -> dict[str, str]:
        return {"tag": spec.tag}

    yield TEST_OPERATION
    clear_operations()


@pytest.fixture
def processing_config(test_operation: str) -> ProcessingConfig:
    return ProcessingConfig(enabled=True, enabled_operations=frozenset({test_operation}))
