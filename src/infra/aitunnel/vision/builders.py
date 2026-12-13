import base64
from collections.abc import Mapping
from decimal import Decimal

from openai.types.chat import ChatCompletionMessageParam
from openai.types.shared_params import ResponseFormatJSONSchema

from src.application.imaging.dtos import PreparedImage
from src.application.inference import ReportedCharge, Usage, UsageMetric
from src.application.vision.types import ImageKind

from .dtos import ChatCompletionUsage


def build_messages(
    image: PreparedImage,
    *,
    system_prompt: str,
    prompt: str,
    language: str,
) -> list[ChatCompletionMessageParam]:
    encoded = base64.b64encode(image.content).decode("ascii")
    data_url = f"data:{image.mime_type};base64,{encoded}"
    return [
        {
            "role": "system",
            "content": f"{system_prompt}\n\nReturn the result in language: {language}.",
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": prompt,
                },
                {
                    "type": "image_url",
                    "image_url": {"url": data_url},
                },
            ],
        },
    ]


def build_response_format() -> ResponseFormatJSONSchema:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "vision_result",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": [kind.value for kind in ImageKind],
                        "description": "Primary type of the image.",
                    },
                    "description": {
                        "type": "string",
                        "description": "Concise visual analysis addressing the requested task.",
                    },
                    "observations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Important facts grounded in visible image contents.",
                    },
                    "limitations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Relevant details that cannot be reliably determined from the image.",
                    },
                },
                "required": [
                    "kind",
                    "description",
                    "observations",
                    "limitations",
                ],
                "additionalProperties": False,
            },
        },
    }


def map_usage(usage: ChatCompletionUsage | None, *, headers: Mapping[str, str]) -> Usage:
    metrics: dict[str, Decimal] = {UsageMetric.INPUT_IMAGES.value: Decimal(1)}

    if usage is not None:
        values = {
            UsageMetric.INPUT_TOKENS: usage.prompt_tokens,
            UsageMetric.OUTPUT_TOKENS: usage.completion_tokens,
            UsageMetric.TOTAL_TOKENS: usage.total_tokens,
            UsageMetric.CACHED_INPUT_TOKENS: (
                usage.prompt_tokens_details.cached_tokens
                if usage.prompt_tokens_details is not None
                else None
            ),
            UsageMetric.REASONING_TOKENS: (
                usage.completion_tokens_details.reasoning_tokens
                if usage.completion_tokens_details is not None
                else None
            ),
        }

        metrics.update({metric.value: Decimal(value) for metric, value in values.items() if value is not None})

    cost = _resolve_cost(usage, headers=headers)

    return Usage(
        metrics=metrics,
        reported_charge=ReportedCharge(amount=cost, currency="RUB") if cost is not None else None,
    )


def _resolve_cost(usage: ChatCompletionUsage | None, *, headers: Mapping[str, str]) -> Decimal | None:
    pending = headers.get("x-aitunnel-cost-pending", "").lower()

    if pending == "true":
        return None

    if usage is not None:
        if usage.cost_rub is not None:
            return usage.cost_rub

        if usage.cost is not None:
            return usage.cost

    if (header := headers.get("cost-rub")) is not None:
        return Decimal(header)

    return None
