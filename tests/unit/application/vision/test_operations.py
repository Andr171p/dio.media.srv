"""Vision resolves a reproducible job execution and deduplicates equivalent requests."""

from collections.abc import Awaitable, Callable, Iterator
from functools import partial

import pytest
from pydantic import SecretStr, ValidationError

from src.application.inference import ModelRef
from src.application.processing.commands import create_processing_job
from src.application.processing.config import ProcessingConfig
from src.application.processing.dtos import CreateProcessingJobDTO
from src.application.processing.operations import register_operation
from src.application.vision import operations
from src.application.vision.config import VisionConfig, VisionProfile
from src.application.vision.dtos import VisionExecution, VisionSpec
from src.application.vision.exceptions import UnsupportedVisionConfigurationError, UnsupportedVisionInputError
from src.application.vision.prompts import DEFAULT_VISION_PROMPT, VISION_PROMPT_VERSION, resolve_system_prompt
from src.application.vision.types import VisionMode
from src.domain.assets import Asset
from src.domain.processing import JsonObject, ProcessingJob
from src.infra.providers.aitunnel import AiTunnelConfig
from src.infra.temporal.config import VisionWorkerConfig
from tests.support.factories.assets import build_file_meta, build_ready_asset
from tests.support.factories.auth import build_auth_user
from tests.support.fakes.outbox import FakeOutboxStore
from tests.support.fakes.repositories import FakeAssetRepository, FakeProcessingJobRepository
from tests.support.fakes.uow import FakeUnitOfWork
from tests.support.operations import clear_operations

pytestmark = pytest.mark.unit

MODELS = {"test-provider": ("model-a", "model-b")}
PROMPT = "Опиши окно «Склад» и символ &."


@pytest.fixture
def vision_config() -> VisionConfig:
    model = ModelRef(provider="test-provider", id="model-a")
    return VisionConfig(
        fast=VisionProfile(model=model, max_output_tokens=256, max_image_side=640),
        balanced=VisionProfile(model=model, max_output_tokens=512, max_image_side=1280),
        accuracy=VisionProfile(model=model, max_output_tokens=1024, max_image_side=2560),
    )


@pytest.fixture
def image_asset() -> Asset:
    return build_ready_asset(meta=build_file_meta(content_type="image/png"))


@pytest.fixture
def create_job(
    vision_config: VisionConfig,
    image_asset: Asset,
) -> Iterator[Callable[[JsonObject], Awaitable[ProcessingJob]]]:
    clear_operations()
    register_operation("vision", VisionSpec)(
        partial(operations.prepare_vision, config=vision_config, supported_models=MODELS)
    )
    repository = FakeProcessingJobRepository()
    asset_repository = FakeAssetRepository([image_asset])
    auth = build_auth_user(user_id=image_asset.created_by, organization_id=image_asset.scope.organization_id)

    async def create(params: JsonObject) -> ProcessingJob:
        return await create_processing_job(
            auth,
            image_asset.id,
            CreateProcessingJobDTO(operation="vision", params=params),
            image_asset.scope,
            config=ProcessingConfig(enabled=True, enabled_operations=frozenset({"vision"})),
            asset_repository=asset_repository,
            job_repository=repository,
            outbox=FakeOutboxStore(),
            uow=FakeUnitOfWork(),
        )

    try:
        yield create
    finally:
        clear_operations()


@pytest.mark.parametrize(
    ("mode", "tokens", "side"),
    [
        (VisionMode.FAST, 256, 640),
        (VisionMode.BALANCED, 512, 1280),
        (VisionMode.ACCURACY, 1024, 2560),
    ],
)
def test_modes_apply_their_own_limits_with_a_shared_model(
    image_asset: Asset,
    vision_config: VisionConfig,
    mode: VisionMode,
    tokens: int,
    side: int,
) -> None:
    execution = VisionExecution.model_validate(
        operations.prepare_vision(image_asset, VisionSpec(mode=mode), config=vision_config, supported_models=MODELS)
    )

    assert execution.model == ModelRef(provider="test-provider", id="model-a")
    assert execution.max_output_tokens == tokens
    assert execution.max_image_side == side
    assert execution.prompt == DEFAULT_VISION_PROMPT.strip()
    assert execution.prompt_version == VISION_PROMPT_VERSION


async def test_created_job_keeps_its_instructions_and_limits_after_config_changes(
    create_job: Callable[[JsonObject], Awaitable[ProcessingJob]],
    vision_config: VisionConfig,
) -> None:
    job = await create_job({"prompt": PROMPT})

    vision_config.balanced = vision_config.fast
    new_job = await create_job({"prompt": PROMPT})

    execution = VisionExecution.model_validate(job.execution)
    assert execution.prompt == PROMPT
    assert resolve_system_prompt(execution.prompt_version)
    assert execution.max_image_side == 1280
    assert execution.max_output_tokens == 512
    assert new_job.fingerprint != job.fingerprint


async def test_equivalent_analysis_reuses_fingerprint_across_transport_configuration_changes(
    create_job: Callable[[JsonObject], Awaitable[ProcessingJob]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = await create_job({"language": "RU", "prompt": PROMPT})

    monkeypatch.setenv("AITUNNEL_TIMEOUT", "27")
    monkeypatch.setenv("VISION_WORKER_MAX_CONCURRENT_ACTIVITIES", "19")
    assert AiTunnelConfig(api_key=SecretStr("test")).timeout == 27
    assert VisionWorkerConfig().max_concurrent_activities == 19
    second = await create_job({"language": "ru", "prompt": PROMPT})

    assert second.fingerprint == first.fingerprint
    assert second.id == first.id


@pytest.mark.parametrize(
    "changed", ["prompt", "language", "model", "prompt_version", "max_image_side", "max_output_tokens"]
)
async def test_semantic_vision_changes_invalidate_fingerprint(
    create_job: Callable[[JsonObject], Awaitable[ProcessingJob]],
    vision_config: VisionConfig,
    monkeypatch: pytest.MonkeyPatch,
    changed: str,
) -> None:
    first = await create_job({})
    params: JsonObject = {}
    if changed == "prompt":
        params["prompt"] = PROMPT
    elif changed == "language":
        params["language"] = "en"
    elif changed == "prompt_version":
        monkeypatch.setattr(operations, "VISION_PROMPT_VERSION", "next-version")
    else:
        values = {
            "model": ModelRef(provider="test-provider", id="model-b"),
            "max_image_side": 1920,
            "max_output_tokens": 768,
        }
        vision_config.balanced = vision_config.balanced.model_copy(update={changed: values[changed]})

    second = await create_job(params)

    assert second.fingerprint != first.fingerprint


@pytest.mark.parametrize("prompt", ["", " \t\n", "a" * 4001, 123, {"text": "invalid"}])
def test_invalid_prompt_is_rejected(prompt: object) -> None:
    with pytest.raises(ValidationError) as error:
        VisionSpec.model_validate({"prompt": prompt})

    assert error.value.errors()[0]["loc"] == ("prompt",)


def test_unsupported_asset_type_is_rejected(vision_config: VisionConfig) -> None:
    asset = build_ready_asset(meta=build_file_meta(content_type="application/pdf"))

    with pytest.raises(UnsupportedVisionInputError):
        operations.prepare_vision(asset, VisionSpec(), config=vision_config, supported_models=MODELS)


def test_unavailable_model_is_rejected(image_asset: Asset, vision_config: VisionConfig) -> None:
    with pytest.raises(UnsupportedVisionConfigurationError):
        operations.prepare_vision(image_asset, VisionSpec(), config=vision_config, supported_models={})
