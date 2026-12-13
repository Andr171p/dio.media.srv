"""HTTP and result contracts for Vision implementations backed by chat completions."""

import base64
import json
import logging
import re
from decimal import Decimal
from http import HTTPStatus

import pytest

from src.application.imaging.dtos import PreparedImage
from src.application.inference import InferenceResponse, UsageMetric
from src.application.inference.provider_errors import ProviderError, ProviderErrorType
from src.application.vision.dtos import VisionResult
from src.application.vision.exceptions import UnsupportedVisionInputError
from src.application.vision.types import ImageKind
from src.infra.aitunnel.vision.consts import MAX_IMAGE_BYTES, MAX_RESPONSE_BYTES
from tests.contracts.vision.http_exchange import AnalyzerContract, WireExchange

pytestmark = pytest.mark.unit

SYSTEM = "Describe what is visible."
PROMPT = 'Найди «ошибку» и сохрани символы & "\\".'
LANGUAGE = "en"
TOKENS = 567


async def _analyze(implementation: AnalyzerContract, image: PreparedImage) -> InferenceResponse[VisionResult]:
    return await implementation.analyzer.analyze(
        image,
        model=implementation.model,
        system_prompt=SYSTEM,
        prompt=PROMPT,
        language=LANGUAGE,
        max_output_tokens=TOKENS,
    )


async def test_request_preserves_task_and_inline_image_without_enabling_tools(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
) -> None:
    await _analyze(implementation, prepared_image)

    (request,) = wire.requests
    assert request.method == "POST"
    assert request.url.path == "/v1/chat/completions"
    for header, expected in implementation.privacy_headers.items():
        assert request.headers[header] == expected
    body = json.loads(request.content)
    assert body["model"] == implementation.model
    assert body["max_tokens"] == TOKENS
    assert body["stream"] is False
    assert body["n"] == 1
    assert {"tools", "tool_choice", "functions", "function_call", "models", "fallback_models"}.isdisjoint(body)

    system, user = body["messages"]
    assert system["role"] == "system"
    assert SYSTEM in system["content"]
    instruction = system["content"].split(SYSTEM, 1)[1]
    assert re.search(rf"\blanguage\b[^\n]*\b{LANGUAGE}\b", instruction, re.IGNORECASE)
    assert PROMPT not in system["content"]
    assert user["role"] == "user"
    text, image = user["content"]
    assert text == {"type": "text", "text": PROMPT}
    assert image["type"] == "image_url"
    prefix, data = image["image_url"]["url"].split(",", 1)
    assert prefix == f"data:{prepared_image.mime_type};base64"
    assert base64.b64decode(data, validate=True) == prepared_image.content


async def test_wire_schema_matches_vision_result(
    implementation: AnalyzerContract, wire: WireExchange, prepared_image: PreparedImage
) -> None:
    await _analyze(implementation, prepared_image)

    (request,) = wire.requests
    response_format = json.loads(request.content)["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    schema = response_format["json_schema"]["schema"]
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == set(VisionResult.model_fields)
    assert set(schema["required"]) == {name for name, field in VisionResult.model_fields.items() if field.is_required()}
    assert set(schema["properties"]["kind"]["enum"]) == {kind.value for kind in ImageKind}
    for collection in ("observations", "limitations"):
        assert schema["properties"][collection]["type"] == "array"
        assert schema["properties"][collection]["items"]["type"] == "string"


async def test_response_normalizes_result_and_ignores_external_metadata(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
    vision_payload: dict,
) -> None:
    wire.response["gateway_extension"] = {"field": 1}
    wire.response["choices"][0]["message"]["gateway_extension"] = True
    wire.response["model"] = implementation.model

    response = await _analyze(implementation, prepared_image)

    assert response.result == VisionResult.model_validate(vision_payload)
    assert response.model == implementation.model
    assert response.provider_request_id == "vision-request-1"
    assert response.usage.metrics == {UsageMetric.INPUT_IMAGES: Decimal(1)}
    assert response.usage.reported_charge is None


@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        ("markdown", "invalid_vision_result"),
        ("malformed", "invalid_vision_result"),
        ("missing_field", "invalid_vision_result"),
        ("unknown_kind", "invalid_vision_result"),
        ("empty_content", "empty_response"),
        ("null_content", "empty_response"),
        ("empty_choices", "unexpected_choices_count"),
        ("multiple_choices", "unexpected_choices_count"),
        ("length", "truncated_response"),
        ("content_filter", "content_filtered"),
        ("refusal", "model_refusal"),
        ("tool_call", "unexpected_finish_reason"),
        ("oversized", "response_too_large"),
    ],
)
async def test_invalid_or_incomplete_response_is_rejected(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
    vision_payload: dict,
    scenario: str,
    code: str,
) -> None:
    choice = wire.response["choices"][0]
    message = choice["message"]
    if scenario == "missing_field":
        del vision_payload["observations"]
        message["content"] = json.dumps(vision_payload)
    elif scenario == "unknown_kind":
        message["content"] = json.dumps({**vision_payload, "kind": "unknown"})
    elif scenario == "empty_choices":
        wire.response["choices"] = []
    elif scenario == "multiple_choices":
        wire.response["choices"].append({**choice, "index": 1})
    elif scenario in {"length", "content_filter"}:
        choice["finish_reason"] = scenario
    elif scenario == "refusal":
        message["refusal"] = "Denied"
    elif scenario == "tool_call":
        message["tool_calls"] = [{"id": "unexpected", "type": "function"}]
    elif scenario == "oversized":
        wire.content = json.dumps({**wire.response, "padding": "x" * MAX_RESPONSE_BYTES}).encode()
    else:
        message["content"] = {
            "markdown": f"```json\n{message['content']}\n```",
            "malformed": '{"kind":',
            "empty_content": " \n",
            "null_content": None,
        }[scenario]

    with pytest.raises(ProviderError) as error:
        await _analyze(implementation, prepared_image)

    assert error.value.error_type is ProviderErrorType.INVALID_RESPONSE
    assert error.value.code == code
    assert error.value.request_id == "vision-request-1"


@pytest.mark.parametrize("status", [HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.SERVICE_UNAVAILABLE])
async def test_sdk_does_not_repeat_failed_inference(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
    status: HTTPStatus,
) -> None:
    wire.status = status
    wire.response = {"error": {"message": "Unavailable"}}
    wire.headers["retry-after"] = "0"

    with pytest.raises(ProviderError) as error:
        await _analyze(implementation, prepared_image)

    assert error.value.status_code == status
    assert error.value.request_id == "vision-request-1"
    assert len(wire.requests) == 1


@pytest.mark.security
async def test_echoed_input_is_redacted_from_provider_error_and_logs(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
    caplog: pytest.LogCaptureFixture,
) -> None:
    encoded = base64.b64encode(prepared_image.content).decode()
    wire.response["choices"][0]["message"]["content"] = f"{PROMPT} {encoded}"
    wire.headers = {}

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError) as error:
        await _analyze(implementation, prepared_image)

    assert error.value.request_id == "vision-completion-1"
    for sensitive in (PROMPT, encoded):
        assert sensitive not in str(error.value)
        assert sensitive not in caplog.text


@pytest.mark.parametrize(
    "image",
    [
        PreparedImage(content=b"https://images.example.test/source.png", mime_type="text/uri-list", width=1, height=1),
        PreparedImage(content=b"x" * (MAX_IMAGE_BYTES + 1), mime_type="image/png", width=1, height=1),
        PreparedImage(content=b"png", mime_type="image/png", width=4096, height=4096),
    ],
    ids=["external-url", "prepared-bytes", "prepared-pixels"],
)
async def test_invalid_prepared_input_is_never_sent(
    implementation: AnalyzerContract, wire: WireExchange, image: PreparedImage
) -> None:
    with pytest.raises(UnsupportedVisionInputError):
        await _analyze(implementation, image)

    assert not wire.requests


class MalformedPriceDiscardedResultError(AssertionError):
    """Only the known price parsing failure is expected."""


@pytest.mark.xfail(
    strict=True,
    raises=MalformedPriceDiscardedResultError,
    reason="Price parsing currently invalidates the entire response",
)
@pytest.mark.parametrize(
    ("body", "headers"),
    [
        ({"cost_rub": "-0.01"}, {}),
        ({}, {"cost-rub": "invalid"}),
    ],
    ids=["body", "header"],
)
async def test_malformed_price_leaves_token_consumption_intact(
    implementation: AnalyzerContract,
    wire: WireExchange,
    prepared_image: PreparedImage,
    body: dict,
    headers: dict[str, str],
) -> None:
    wire.response["usage"] = {"prompt_tokens": 13, **body}
    wire.headers.update(headers)

    try:
        response = await _analyze(implementation, prepared_image)
    except ProviderError as error:
        assert error.error_type is ProviderErrorType.INVALID_RESPONSE
        assert error.code == "invalid_response_payload"
        raise MalformedPriceDiscardedResultError from error

    assert response.usage is not None
    assert response.usage.metrics[UsageMetric.INPUT_TOKENS] == 13
    assert response.usage.reported_charge is None
