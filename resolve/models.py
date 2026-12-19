"""API contracts. These Pydantic models are the shapes that cross the HTTP boundary."""
from __future__ import annotations

from datetime import date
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


class IngestResult(BaseModel):
    record_id: int
    created: bool                     # False if this document was already ingested
    entity_id: int
    entity_created: bool
    merged_entity_ids: list[int]      # entities absorbed because this record bridged them
    candidates_compared: int
    reconciliations: list[ReconciliationOut]


class StatsOut(BaseModel):
    records: int
    entities: int
    claims: int
    match_edges: dict[str, int]
    reconciliations_by_status: dict[str, int]
    reconciliations_by_contradiction: dict[str, int]
    data_disclosure: str = "All data in this system is synthetic."
