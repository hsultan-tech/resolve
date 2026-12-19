"""API contracts. These Pydantic models are the shapes that cross the HTTP boundary."""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, Field


class RecordIn(BaseModel):
    """A document handed to Resolve for ingestion."""
    source_type: str = Field(examples=["application"])
    source_system: str = Field(examples=["loan_portal"])
    external_id: str
    document_date: date
    raw_text: str = Field(min_length=1)


class EvidenceChecks(BaseModel):
    span: bool     # quote is exactly the text at the stored offsets
    value: bool    # re-reading the quote reproduces the claimed value
    hash: bool     # source document unchanged since ingestion


class EvidenceOut(BaseModel):
    """One claim, with enough information to check it against its source."""
    claim_id: int
    record_id: int
    source_type: str
    source_system: str
    document_date: date
    value: str
    quote: str
    span_start: int
    span_end: int
    verified: bool            # computed when the response is built, not stored
    checks: EvidenceChecks


class CandidateOut(BaseModel):
    value: str
    score: float
    claim_ids: list[int]


class ReconciliationOut(BaseModel):
    id: int
    entity_id: int
    attribute: str
    period: str
    status: str                       # RESOLVED | UNRESOLVED | INSUFFICIENT_EVIDENCE
    contradiction_type: str
    resolved_value: Optional[str]     # present only when status == RESOLVED
    rule: str
    rationale: str
    candidates: list[CandidateOut]
    supporting: list[EvidenceOut]
    conflicting: list[EvidenceOut]


class MatchEdgeOut(BaseModel):
    record_a: int
    record_b: int
    score: float
    decision: str                     # match | possible | conflict
    features: dict


class RecordSummary(BaseModel):
    id: int
    source_type: str
    source_system: str
    external_id: str
    document_date: date
    name_raw: Optional[str]


class RecordOut(RecordSummary):
    raw_text: str
    content_hash: str
    entity_id: Optional[int]


class EntitySummary(BaseModel):
    id: int
    canonical_name: Optional[str]
    record_count: int
    unresolved_count: int


class EntityOut(BaseModel):
    id: int
    canonical_name: Optional[str]
    records: list[RecordSummary]
    match_edges: list[MatchEdgeOut]   # why these records are together (and near-misses)


class CaseOut(BaseModel):
    """A question the deterministic rules could not decide: a candidate for investigation."""
    kind: str                         # identity | claim
    entity_a: int
    entity_b: Optional[int] = None    # identity cases
    reconciliation_id: Optional[int] = None   # claim cases


class IngestResult(BaseModel):
    record_id: int
    created: bool                     # False if this document was already ingested
    entity_id: int
    entity_created: bool
    merged_entity_ids: list[int]      # entities absorbed because this record bridged them
    candidates_compared: int
    reconciliations: list[ReconciliationOut]
    open_cases: list[CaseOut] = []    # undecided questions about this entity after the update


class StatsOut(BaseModel):
    records: int
    entities: int
    claims: int
    match_edges: dict[str, int]
    reconciliations_by_status: dict[str, int]
    reconciliations_by_contradiction: dict[str, int]
    data_disclosure: str = "All data in this system is synthetic."


# ------------------------------------------------------- investigations ----
class QueueOut(BaseModel):
    """What would be investigated next, and how many undecided items were filtered out."""
    funnel: dict[str, dict[str, int]]
    cases: list[CaseOut]


class InvestigationRequest(BaseModel):
    kind: str = Field(pattern="^(identity|claim)$")
    entity_a: Optional[int] = None
    entity_b: Optional[int] = None
    reconciliation_id: Optional[int] = None
    model: Optional[str] = None       # one of availability.models; default: the configured model


class InvestigationOut(BaseModel):
    id: int
    kind: str
    subject: dict
    adapter: str
    model: Optional[str]
    scripted: bool                    # True = scripted test adapter. NOT a model. Show this in the UI.
    status: str                       # running | completed
    termination: Optional[str]        # why the loop stopped
    outcome: Optional[str]            # applied | rejected | abstained | failed
    proposal: Optional[dict]          # what the agent asked for, with its cited quotes
    validation: Optional[dict]        # the verifier's checks, one by one
    steps: int
    tool_calls: int
    input_tokens: int                 # all input tokens, cached or not
    output_tokens: int
    cache_read_tokens: int = 0        # part of input_tokens served from the prompt cache
    cache_write_tokens: int = 0
    cost_usd: Optional[float]         # estimate from list prices; null for scripted runs
    latency_ms: Optional[int]
    started_at: datetime
    finished_at: Optional[datetime]


class InvestigationEventOut(BaseModel):
    """One step of an investigation. Poll with ?after=<last seq> to follow a run."""
    seq: int
    type: str    # case_opened | model_turn | tool_result | model_error | proposal | terminated | validation | outcome
    payload: dict
    at: datetime


class BudgetOut(BaseModel):
    limit_usd: float                  # config.INVESTIGATION_BUDGET_USD
    spent_usd: float                  # estimated cost of all real-model runs stored
    remaining_usd: float


class ModelOption(BaseModel):
    id: str
    input_usd_per_mtok: float
    output_usd_per_mtok: float
    is_default: bool


class InvestigationAvailability(BaseModel):
    available: bool
    adapter: Optional[str] = None
    model: Optional[str] = None
    scripted: Optional[bool] = None
    reason: Optional[str] = None      # why not, when unavailable
    models: list[ModelOption] = []    # what may be chosen per request
    prompt_version: str = ""
    max_concurrent: int = 0
    running: int = 0
    budget: Optional[BudgetOut] = None


class UsageByModel(BaseModel):
    model: Optional[str]
    adapter: str
    scripted: bool
    investigations: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost_usd: Optional[float]


class UsageTotals(BaseModel):
    investigations: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost_usd: float


class UsageOut(BaseModel):
    budget: BudgetOut
    running: int
    max_concurrent: int
    totals: UsageTotals
    by_model: list[UsageByModel]


class GraphNode(BaseModel):
    id: str                           # 'record:12' | 'value:88' | 'entity:7'
    type: str                         # record | value | entity
    label: str
    data: dict


class GraphEdge(BaseModel):
    source: str
    target: str
    type: str                         # match | possible | conflict | asserts | verified_link
    data: dict


class GraphOut(BaseModel):
    """Everything that explains one entity, as nodes and edges:
    records --match/possible/conflict--> records   (why they are, or are not, together)
    records --asserts--> values                    (each claim, with its exact quote and span)
    records --verified_link--> records             (relationships established by investigations)
    """
    entity_id: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]
