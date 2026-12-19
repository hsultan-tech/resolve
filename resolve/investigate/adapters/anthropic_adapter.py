"""Real model adapter: Anthropic Messages API, manual tool loop.

The harness owns the loop; this file only translates one request and one
response between the neutral types and the Anthropic SDK.

Requires `pip install anthropic` and credentials (ANTHROPIC_API_KEY, or a
profile from `ant auth login`). Without them `from_environment()` raises
AdapterUnavailable — nothing falls back to a simulation.

STATUS: request/response translation is unit-tested against a fake client.
It has NOT been exercised against the live API in this repository (no
credentials were available when it was written).
"""
from __future__ import annotations

from typing import Any, Optional

from ... import config
from ..types import (AdapterError, AdapterUnavailable, ModelTurn, ToolCall, ToolSpec,
                     Transcript, Usage)

# If the primary model declines a request on policy grounds, let the API retry
# it on a fallback model inside the same call (beta feature, on by default).
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def to_messages(transcript: Transcript) -> list[dict]:
    """Neutral transcript -> Anthropic `messages`."""
    messages: list[dict] = []
    for item in transcript:
        if item["role"] == "user":
            messages.append({"role": "user", "content": item["text"]})
        elif item["role"] == "assistant":
            # Replay the provider's own content blocks unchanged (thinking blocks
            # and tool_use blocks must come back exactly as they were sent).
            messages.append({"role": "assistant", "content": item["turn"].raw})
        else:
            # All results of one turn go back together in ONE user message.
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content,
                 **({"is_error": True} if r.is_error else {})}
                for r in item["results"]]})
    return messages


def to_tools(tools: list[ToolSpec]) -> list[dict]:
    # strict: the API guarantees arguments match the schema
    return [{"name": t.name, "description": t.description, "input_schema": t.input_schema,
             "strict": True} for t in tools]


_STOP_REASONS = {"tool_use": "tool_use", "end_turn": "end_turn", "max_tokens": "max_tokens",
                 "refusal": "refusal"}


def to_turn(response: Any) -> ModelTurn:
    """Anthropic response -> neutral ModelTurn."""
    text = "".join(b.text for b in response.content if b.type == "text")
    calls = [ToolCall(id=b.id, name=b.name, arguments=dict(b.input))
             for b in response.content if b.type == "tool_use"]
    cache_read = getattr(response.usage, "cache_read_input_tokens", 0) or 0
    cache_write = getattr(response.usage, "cache_creation_input_tokens", 0) or 0
    usage = Usage(
        input_tokens=response.usage.input_tokens + cache_read + cache_write,
        output_tokens=response.usage.output_tokens,
        cache_read_tokens=cache_read, cache_write_tokens=cache_write)
    return ModelTurn(text, calls, usage, _STOP_REASONS.get(response.stop_reason, "other"),
                     raw=response.content)


class AnthropicAdapter:
    name = "anthropic"
    scripted = False

    def __init__(self, client: Any, model: str = config.INVESTIGATION_MODEL,
                 effort: str = config.INVESTIGATION_EFFORT, use_fallbacks: bool = True):
        self.client = client
        self.model = model
        self.effort = effort
        self.use_fallbacks = use_fallbacks

    @classmethod
    def from_environment(cls, model: Optional[str] = None) -> "AnthropicAdapter":
        try:
            import anthropic
        except ImportError as error:
            raise AdapterUnavailable("the 'anthropic' package is not installed") from error
        client = anthropic.Anthropic()          # credentials are resolved from the environment
        # The client constructs happily with nothing to authenticate with, and
        # only fails on the first request. Check now, so "unavailable" is
        # reported before any investigation row is opened.
        if not (client.api_key or client.auth_token or getattr(client, "credentials", None)):
            raise AdapterUnavailable(
                "no Anthropic credentials found (run `ant auth login`, or set ANTHROPIC_API_KEY)")
        return cls(client, model or config.INVESTIGATION_MODEL)

    def with_model(self, model: str) -> "AnthropicAdapter":
        """The same client and settings, another model (chosen per request)."""
        return AnthropicAdapter(self.client, model, self.effort, self.use_fallbacks)

    def complete(self, system: str, transcript: Transcript, tools: list[ToolSpec],
                 max_output_tokens: int) -> ModelTurn:
        import anthropic

        request = dict(
            model=self.model,
            max_tokens=max_output_tokens,
            # The system prompt and tool list are identical for every case: cache them.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=to_tools(tools),
            messages=to_messages(transcript),
            output_config={"effort": self.effort},
        )
        try:
            if self.use_fallbacks:
                response = self.client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **request)
            else:
                response = self.client.messages.create(**request)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise AdapterUnavailable(f"Anthropic credentials rejected: {error}") from error
        except anthropic.RateLimitError as error:
            raise AdapterError(f"rate limited: {error}") from error
        except anthropic.APIStatusError as error:
            if error.status_code >= 500:
                raise AdapterError(f"server error {error.status_code}") from error
            raise                               # a 4xx is a bug in our request: fail loudly
        except anthropic.APIConnectionError as error:
            raise AdapterError(f"connection error: {error}") from error
        return to_turn(response)


def estimate_cost_usd(model: Optional[str], usage: Usage) -> Optional[float]:
    """Cost estimated from list prices. Ignores cache discounts, so it is an upper bound."""
    prices = config.MODEL_PRICES_PER_MTOK.get(model or "")
    if prices is None:
        return None
    return round((usage.input_tokens * prices[0] + usage.output_tokens * prices[1]) / 1e6, 6)
