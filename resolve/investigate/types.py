"""Provider-neutral types. Nothing in this file knows which model vendor is in use."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol


# ------------------------------------------------------- model interface ---
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict            # JSON Schema, closed (additionalProperties: false)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class Usage:
    input_tokens: int = 0          # ALL input tokens, cached or not
    output_tokens: int = 0
    cache_read_tokens: int = 0     # the part of input_tokens served from the prompt cache
    cache_write_tokens: int = 0    # the part of input_tokens written to the prompt cache


@dataclass
class ModelTurn:
    """One response from a model."""
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    stop_reason: str              # tool_use | end_turn | max_tokens | refusal | other
    raw: Any = None               # provider payload, replayed verbatim on the next request


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str                  # JSON text
    is_error: bool = False


# The conversation so far is a list of these dicts:
#   {"role": "user", "text": str}
#   {"role": "assistant", "turn": ModelTurn}
#   {"role": "tool", "results": list[ToolResult]}
Transcript = list[dict]


class ModelAdapter(Protocol):
    """Anything that can take a conversation plus tool definitions and answer.
    Implement this to plug in another provider."""
    name: str                     # e.g. 'anthropic', 'scripted:oracle'
    model: Optional[str]
    scripted: bool                # True = canned behaviour for tests, not a real model

    def complete(self, system: str, transcript: Transcript, tools: list[ToolSpec],
                 max_output_tokens: int) -> ModelTurn: ...


class AdapterError(Exception):
    """A model call failed in a way worth retrying (network, rate limit, 5xx)."""


class AdapterUnavailable(Exception):
    """No usable model: missing SDK or credentials. Never simulated around."""


# ----------------------------------------------------------------- cases ---
@dataclass(frozen=True)
class Case:
    """One question for the agent.

    identity: do the records of entity_a and entity_b describe one business?
    claim:    which candidate value of an UNRESOLVED reconciliation is right?
    """
    kind: str                               # identity | claim
    entity_a: int
    entity_b: Optional[int] = None          # identity cases only
    reconciliation_id: Optional[int] = None  # claim cases only


@dataclass
class Evidence:
    """A quote the agent submitted, after mechanical checking."""
    id: str
    record_id: int
    quote: str
    accepted: bool
    reason: str = ""              # why it was not accepted
    span_start: int = -1
    injection_signals: list[str] = field(default_factory=list)


@dataclass
class Proposal:
    """What the agent asks for. It is a request, never an action."""
    kind: str                     # relationship | claim_resolution
    # relationship: same_entity | distinct | successor | undetermined
    # claim_resolution: select | abstain
    decision: str
    evidence_ids: list[str]
    rationale: str
    value: Optional[str] = None   # claim_resolution/select: the candidate value chosen


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class Validation:
    accepted: bool                # may the deterministic layer apply this proposal?
    action: str                   # merge | link_successor | link_distinct | resolve_claim | none
    checks: list[Check]
    basis: str = ""               # third_party | self_reported (who wrote the deciding evidence)

    @property
    def failed(self) -> list[str]:
        return [c.name for c in self.checks if not c.passed]


@dataclass
class Limits:
    max_steps: int
    max_tool_calls: int
    max_total_tokens: int
    max_invalid_calls: int
    max_model_errors: int
    timeout_seconds: float
    max_output_tokens: int


@dataclass
class Outcome:
    """Everything one investigation run produced."""
    termination: str              # proposal_submitted | no_proposal | step_limit | tool_call_limit |
                                  # token_budget | invalid_call_limit | model_error | refusal | timeout
    proposal: Optional[Proposal]
    evidence: dict[str, Evidence]
    events: list[dict]
    steps: int = 0
    tool_calls: int = 0
    usage: Usage = field(default_factory=Usage)
    latency_ms: int = 0
