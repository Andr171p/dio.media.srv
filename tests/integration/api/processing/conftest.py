from __future__ import annotations

import pytest

from src.api.dependencies import processing as processing_deps
from src.application.processing.config import ProcessingConfig
from src.application.processing.dtos import ProcessingSpec
from src.application.processing.operations import register_operation
from tests.support.operations import clear_operations

API_TEST_OPERATION = "api_integration_op"


class ApiIntegrationSpec(ProcessingSpec):
    tag: str = "default"


@pytest.fixture(autouse=True)
def enable_api_processing_operation(monkeypatch: pytest.MonkeyPatch):
    clear_operations()

    @register_operation(API_TEST_OPERATION, ApiIntegrationSpec)
    def _prepare(_asset, spec: ApiIntegrationSpec) -> dict[str, str]:
        return {"tag": spec.tag}

    config = ProcessingConfig(enabled=True, enabled_operations=frozenset({API_TEST_OPERATION}))
    monkeypatch.setattr(processing_deps, "processing_config", config)
    monkeypatch.setattr("src.api.routers.user.v1.processing.processing_config", config)
    monkeypatch.setattr("src.api.routers.service.v1.processing.processing_config", config)

    yield

    clear_operations()
