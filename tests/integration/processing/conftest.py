from __future__ import annotations

import pytest

from src.application.processing.config import ProcessingConfig
from src.application.processing.dtos import ProcessingSpec
from src.application.processing.operations import register_operation
from tests.support.operations import clear_operations

INTEGRATION_TEST_OPERATION = "integration_test_op"


class IntegrationTestSpec(ProcessingSpec):
    tag: str = "default"


@pytest.fixture
def test_operation() -> str:
    clear_operations()

    @register_operation(
        INTEGRATION_TEST_OPERATION,
        IntegrationTestSpec,
        schema_version=1,
        processor_version="1",
        result_version=1,
    )
    def _prepare(_asset, spec: IntegrationTestSpec) -> dict[str, str]:
        return {"tag": spec.tag}

    yield INTEGRATION_TEST_OPERATION
    clear_operations()


@pytest.fixture
def processing_config(test_operation: str) -> ProcessingConfig:
    return ProcessingConfig(enabled=True, enabled_operations=frozenset({test_operation}))
