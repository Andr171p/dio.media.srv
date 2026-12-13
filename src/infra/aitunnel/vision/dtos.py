from typing import Annotated

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

Quantity = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class _AiTunnelDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


class PromptTokensDetails(_AiTunnelDTO):
    cached_tokens: NonNegativeInt | None = None


class CompletionTokensDetails(_AiTunnelDTO):
    reasoning_tokens: NonNegativeInt | None = None


class ChatCompletionUsage(_AiTunnelDTO):
    prompt_tokens: NonNegativeInt | None = None
    completion_tokens: NonNegativeInt | None = None
    total_tokens: NonNegativeInt | None = None

    prompt_tokens_details: PromptTokensDetails | None = None
    completion_tokens_details: CompletionTokensDetails | None = None

    cost_rub: Quantity | None = None
    cost: Quantity | None = None


class ChatCompletionMessage(_AiTunnelDTO):
    content: str | None = None
    refusal: str | None = None

    tool_calls: tuple[dict[str, object], ...] | None = None


class ChatCompletionChoice(_AiTunnelDTO):
    index: NonNegativeInt
    message: ChatCompletionMessage
    finish_reason: str | None = None


class ChatCompletionPayload(_AiTunnelDTO):
    id: str | None = None
    model: str | None = None

    choices: tuple[ChatCompletionChoice, ...]

    usage: ChatCompletionUsage | None = None
