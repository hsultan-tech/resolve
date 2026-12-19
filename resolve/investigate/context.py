"""CaseContext: a frozen, in-memory snapshot of everything one case may touch.

Building the snapshot once has three consequences that matter:
  - tools are pure functions over it (fast, testable without a database);
  - the agent physically cannot read outside it (permissions by construction);
  - the verifier checks the proposal against exactly what the agent saw.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from ..extract import Mention
from ..normalize import ADDRESS_ABBREVIATIONS
from .types import Case


@dataclass(frozen=True)
class RecordView:
    id: int
    entity_id: int
    source_type: str
    source_system: str
    document_date: date
    raw_text: str
    mention: Mention


@dataclass(frozen=True)
class ClaimView:
    id: int
    record_id: int
    entity_id: int
    attribute: str
    period: str
    value_norm: str
    as_of: date
    span_start: int
    span_end: int
    quote: str


@dataclass(frozen=True)
class EdgeView:
    record_a: int
    record_b: int
    score: float
    decision: str
    features: dict


@dataclass(frozen=True)
class ReconciliationView:
    id: int
    entity_id: int
    attribute: str
    period: str
    status: str
    contradiction_type: str
    rationale: str
    candidates: list            # [{"value", "score", "claim_ids"}]


@dataclass(frozen=True)
class Identity:
    """Every identifying value seen in an entity's records."""
    names: frozenset[str]
    tax_ids: frozenset[str]
    phones: frozenset[str]
    addresses: frozenset[tuple[str, str, str]]   # (street number, first word of street, zip)


@dataclass
class CaseContext:
    case: Case
    records: dict[int, RecordView]
    claims: list[ClaimView]
    edges: list[EdgeView]
    reconciliations: list[ReconciliationView]
    subject_entities: tuple[int, ...]            # the entities the case is about
    neighbor_entities: tuple[int, ...] = ()      # look-alikes, readable for context only
    _identity_cache: dict[int, Identity] = field(default_factory=dict)

    def entity_records(self, entity_id: int) -> list[RecordView]:
        return sorted((r for r in self.records.values() if r.entity_id == entity_id),
                      key=lambda r: (r.document_date, r.id))

    def identity(self, entity_id: int) -> Identity:
        if entity_id not in self._identity_cache:
            names, tax_ids, phones, addresses = set(), set(), set(), set()
            for r in self.entity_records(entity_id):
                m = r.mention
                if m.name_norm:
                    names.add(m.name_norm)
                if m.tax_id:
                    tax_ids.add(m.tax_id)
                if m.phone:
                    phones.add(m.phone)
                if m.street_num and m.street and m.zip:
                    addresses.add((m.street_num, m.street.split()[0], m.zip))
            self._identity_cache[entity_id] = Identity(
                frozenset(names), frozenset(tax_ids), frozenset(phones), frozenset(addresses))
        return self._identity_cache[entity_id]

    def reconciliation(self, reconciliation_id: int) -> Optional[ReconciliationView]:
        return next((r for r in self.reconciliations if r.id == reconciliation_id), None)


# ---------------------------------------------- identifiers inside free text --
_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})(?!\d)")
_TAX_ID = re.compile(r"(?<!\d)(\d{2})-(\d{7})(?!\d)")


def squash(text: str) -> str:
    """Lower-case, punctuation to spaces, street words abbreviated: the form in
    which we look for an address inside a sentence."""
    tokens = re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split()
    return " ".join(ADDRESS_ABBREVIATIONS.get(t, t) for t in tokens)


def mentions(quote: str, other: Identity, own: Identity) -> dict[str, list[str]]:
    """Which identifying values of `other` appear in `quote` — excluding values
    that also belong to `own` (a shared address is not a cross-reference).

    Returns e.g. {"address": ["12 elm 44301"], "phone": [...], "tax_id": [...], "name": [...]}
    """
    found: dict[str, list[str]] = {}
    flat = f" {squash(quote)} "

    for street_num, street_word, zip_code in sorted(other.addresses - own.addresses):
        # the number immediately followed by the street's first word: '12 elm'
        if f" {street_num} {street_word} " in flat:
            found.setdefault("address", []).append(f"{street_num} {street_word} {zip_code}")

    phones = {"".join(m.groups()) for m in _PHONE.finditer(quote)}
    for phone in sorted((other.phones - own.phones) & phones):
        found.setdefault("phone", []).append(phone)

    tax_ids = {"".join(m.groups()) for m in _TAX_ID.finditer(quote)}
    for tax_id in sorted((other.tax_ids - own.tax_ids) & tax_ids):
        found.setdefault("tax_id", []).append(tax_id)

    # names are compared the way normalize_name writes them ('&' -> 'and', no dots)
    name_flat = quote.lower().replace("&", " and ").replace(".", "")
    name_flat = " " + " ".join(re.sub(r"[^a-z0-9 ]+", " ", name_flat).split()) + " "
    for name in sorted(other.names - own.names):
        if len(name.split()) >= 2 and f" {name} " in name_flat:
            found.setdefault("name", []).append(name)
    return found
