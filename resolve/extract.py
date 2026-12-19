"""Claim extraction: raw document text -> identity fields + claims with spans.

Documents are 'Label: value' lines. For each source type we know which labels
mean what. Every extracted claim remembers exactly where in the text it came
from (span_start, span_end), so it can be checked later:

    raw_text[claim.span_start:claim.span_end] == claim.quote

Lines whose label we do not recognise (free-text notes, for example) are left
alone. Interpreting those is the job of the AI investigation harness.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .normalize import (normalize_name, normalize_phone, normalize_tax_id,
                        normalize_value, parse_address)

# label (lower-case, period suffix removed) -> field, per source type.
# Identity fields: name, tax_id, phone, address. Everything else is an attribute.
LABELS: dict[str, dict[str, str]] = {
    "application": {
        "business name": "name", "ein": "tax_id", "phone": "phone",
        "business address": "address", "annual revenue": "annual_revenue",
        "date established": "incorporation_date",
    },
    "registry": {
        "entity name": "name", "entity status": "business_status",
        "formation date": "incorporation_date", "principal office": "address",
    },
    "tax_transcript": {
        "taxpayer name": "name", "ein": "tax_id", "address": "address",
        "gross receipts": "annual_revenue",
    },
    "bank_statement": {
        "account holder": "name", "mailing address": "address", "phone": "phone",
        "total deposits": "annual_deposits",
    },
    "directory": {
        "listing name": "name", "location": "address", "phone": "phone",
    },
}

# Identity fields that are ALSO recorded as claims about the business.
IDENTITY_AS_ATTRIBUTE = {"name": "legal_name", "address": "address"}

_LINE = re.compile(r"^([^:\n]{1,60}):[ \t]*(\S.*?)[ \t]*$", re.MULTILINE)
_PERIOD = re.compile(r"^(.*?)\s*\((?:fy\s*)?(\d{4})\)$")   # 'annual revenue (fy2024)'


@dataclass(slots=True)
class Mention:
    """The identity fields of one record — what entity resolution compares."""
    name_raw: Optional[str] = None
    name_norm: Optional[str] = None
    tax_id: Optional[str] = None
    phone: Optional[str] = None
    address_norm: Optional[str] = None
    street_num: Optional[str] = None
    street: Optional[str] = None
    zip: Optional[str] = None
    state: Optional[str] = None


@dataclass(slots=True)
class ExtractedClaim:
    attribute: str
    period: str            # '' when the attribute is not periodic, else e.g. 'FY2024'
    value_norm: str
    value_num: Optional[float]
    span_start: int
    span_end: int
    quote: str


def extract(source_type: str, raw_text: str) -> tuple[Mention, list[ExtractedClaim]]:
    labels = LABELS.get(source_type, {})
    mention = Mention()
    claims: list[ExtractedClaim] = []

    for line in _LINE.finditer(raw_text):
        label = line.group(1).strip().lower()
        period = ""
        with_period = _PERIOD.match(label)
        if with_period:
            label, period = with_period.group(1), f"FY{with_period.group(2)}"

        field = labels.get(label)
        if field is None:
            continue
        start, end = line.span(2)
        quote = raw_text[start:end]

        if field == "name":
            mention.name_raw, mention.name_norm = quote, normalize_name(quote)
        elif field == "tax_id":
            mention.tax_id = normalize_tax_id(quote)
        elif field == "phone":
            mention.phone = normalize_phone(quote)
        elif field == "address":
            addr = parse_address(quote)
            if addr:
                mention.address_norm, mention.street_num = addr.norm, addr.street_num
                mention.street, mention.zip, mention.state = addr.street, addr.zip, addr.state

        attribute = IDENTITY_AS_ATTRIBUTE.get(field, field)
        if attribute in ("tax_id", "phone"):
            continue                       # identifiers only; not reconciled as claims
        value = normalize_value(attribute, quote)
        if value is None:
            continue                       # unparseable: no claim rather than a guessed one
        claims.append(ExtractedClaim(attribute, period, value.text, value.number,
                                     start, end, quote))
    return mention, claims
