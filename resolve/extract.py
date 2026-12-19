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

# ---------------------------------------------------------------------------
# Labels this module has never seen are classified by the words in them.
# A label is accepted for a field if it contains one of the field's words and
# none of its "not this" words. ('registered agent address' is an address, but
# not the BUSINESS's address.)
# ---------------------------------------------------------------------------
_NOT_THE_BUSINESS = {"agent", "registrant", "owner", "owners", "contact", "bank", "dba", "trade",
                     "former", "previous", "prior", "old", "plaintiff", "petitioner", "officer",
                     "officers", "principals", "member", "members", "governing", "attorney",
                     "counsel", "landlord", "guarantor", "judge", "court", "category", "file",
                     "form", "user", "first", "last"}
_NAME_LABELS = {"name", "business", "company", "applicant", "borrower", "taxpayer", "merchant",
                "account holder", "defendant", "debtor", "judgment debtor", "respondent"}
_ADDRESS_WORDS = {"address", "office", "location", "domicile", "premises", "street"}
_NOT_AN_ADDRESS = _NOT_THE_BUSINESS | {"mailing", "email", "e", "web", "website", "billing",
                                       "property", "collateral", "ip", "report", "status"}
_TAX_ID_PHRASES = ("tax id", "taxpayer id", "tax identification", "employer identification")
_PHONE_WORDS = {"phone", "telephone", "tel", "mobile", "cell"}
_FOUNDING_PHRASES = ("formation", "formed", "incorporation", "incorporated", "original filing",
                     "initial filing", "registration date", "creation date", "date established",
                     "date organized")
_NOT_FOUNDING = {"dissolution", "dissolved", "inactive", "report", "request", "expiration",
                 "renewal", "due", "last", "amended"}
_STATUS_LABELS = {"status", "entity status", "business status", "standing", "current status"}
_REVENUE_PHRASES = ("gross receipts", "revenue", "gross sales", "annual sales", "total sales")
_NOT_ACTUAL_REVENUE = {"rent", "rents", "projected", "estimated", "forecast", "expected", "target"}


def classify_label(label: str) -> Optional[str]:
    """Which field does a label name? `label` is lower-case words, no punctuation."""
    words = set(label.split())
    if words & {"ein", "fein", "tin"} or any(p in label for p in _TAX_ID_PHRASES):
        return "tax_id"
    if words & _PHONE_WORDS and not words & (_NOT_THE_BUSINESS | {"fax"}):
        return "phone"
    if (label in _NAME_LABELS or label.endswith(" name")) and not words & _NOT_THE_BUSINESS:
        return "name"
    if words & _ADDRESS_WORDS and not words & _NOT_AN_ADDRESS:
        return "address"
    if any(p in label for p in _FOUNDING_PHRASES) and not words & _NOT_FOUNDING:
        return "incorporation_date"
    if label in _STATUS_LABELS:
        return "business_status"
    if any(p in label for p in _REVENUE_PHRASES) and not words & _NOT_ACTUAL_REVENUE:
        return "annual_revenue"
    if label == "total deposits":
        return "annual_deposits"
    return None


# Identity fields that are ALSO recorded as claims about the business.
IDENTITY_AS_ATTRIBUTE = {"name": "legal_name", "address": "address"}

_LINE = re.compile(r"^([^:\n]{1,60}):[ \t]*(\S.*?)[ \t]*$", re.MULTILINE)
# A year anywhere in a label names the period: 'annual revenue (fy2024)', '2024 gross receipts'
_PERIOD = re.compile(r"\(?\b(?:fy\s*|tax year\s*|ty\s*)?((?:19|20)\d{2})\b\)?")
# ...or the whole document states its period once: 'Tax Period Ending: Dec. 31, 2024'
_DOCUMENT_PERIOD = re.compile(
    r"(?:tax period|tax year|fiscal year|period ending|year ended)[^\n]{0,30}?\b((?:19|20)\d{2})\b",
    re.IGNORECASE)

# A postal address, on one line or broken over two (the second line may start
# with a field label such as 'City:').
_ADDRESS = re.compile(r"""
    (?<![\w/$.,-])\d{1,6}[ \t]+                       # street number
    (?:[A-Za-z0-9.'\#&-]+[ \t]*){1,7}?                 # street words, same line
    (?:,[ \t]*(?:suite|ste|unit|apt|floor|fl|bldg|rm)\.?[ \t]*[\w-]+)?
    (?:[ \t]*,[ \t]*|[ \t]*\n[ \t]*(?:[A-Za-z_ ]{1,20}:[ \t]*)?)
    [A-Za-z][A-Za-z .'-]{1,28}?                        # city
    (?:,?[ \t]+|[ \t]+state:[ \t]*)[A-Za-z]{2}         # state
    (?:,?[ \t]+|[ \t]+zip:[ \t]*)\d{5}(?:-\d{4})?      # zip
    (?:,[ \t]*USA)?
    """, re.VERBOSE | re.IGNORECASE)
_TAX_ID = re.compile(r"(?<![\d-])\d{2}-\d{7}(?![\d-])")
_PHONE = re.compile(r"(?<![\d-])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]\d{4}(?![\d-])")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|[A-Z][a-z]+\.? \d{1,2}, \d{4}")
_AMOUNT = re.compile(r"\$?[ \t]?\d[\d,]*(?:\.\d+)?(?:[ \t]?(?:k|m|mm|million|thousand)\b)?", re.IGNORECASE)
_ENTITY_SUFFIX = re.compile(
    r"\b(?:l\.?l\.?c|inc|incorporated|corp|corporation|co|company|ltd|l\.?l\.?p|l\.?p|p\.?l\.?l\.?c|p\.?c)\.?$",
    re.IGNORECASE)
_ROLE_PREFIX = re.compile(r"^(?:owner|president|ceo|manager|managing member|member|partner|"
                          r"principal|director|proprietor)[,:]?[ \t]+", re.IGNORECASE)
_VERSUS = re.compile(r"^[ \t]*(?:v\.?|vs\.?|versus)[ \t]*$", re.IGNORECASE | re.MULTILINE)
# Court captions on one line: 'Hartwell Supply Co. v. Harbor Ridge Plumbing LLC'
_CAPTION = re.compile(r"^.{2,80}?\s+v(?:s)?\.\s+(.{2,80}?)(?:,\s*(?:defendant|respondent).*)?$",
                      re.MULTILINE | re.IGNORECASE)
_PARTY_ROLE = re.compile(r",?[ \t]*(?:defendant|respondent|debtor)s?\.?[ \t]*$", re.IGNORECASE)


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


def _clean_label(raw_label: str) -> tuple[str, str]:
    """'Annual Revenue (FY2024)' -> ('annual revenue', 'FY2024')."""
    label = raw_label.lower()
    period = ""
    year = _PERIOD.search(label)
    if year:
        period = f"FY{year.group(1)}"
        label = label[:year.start()] + " " + label[year.end():]
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", label).split()), period


def _line_of(text: str, position: int) -> tuple[int, int]:
    """(start, end) of the line containing `position`."""
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return start, len(text) if end < 0 else end


def _label_governing(text: str, position: int) -> Optional[str]:
    """The label an unlabelled, indented line belongs to:

        Agent / Registrant: ANTHONY R MARCHETTI
          5512 STATE RD            <- governed by 'agent registrant'
    """
    start, _ = _line_of(text, position)
    indent = len(text[start:position]) - len(text[start:position].lstrip())
    while start > 0:
        start, end = _line_of(text, start - 1)
        line = text[start:end]
        if not line.strip():
            return None
        if len(line) - len(line.lstrip()) < indent or line.rstrip().endswith(":"):
            match = re.match(r"[ \t]*([^:\n]{1,60}):", line)
            return _clean_label(match.group(1))[0] if match else None
    return None


def _find_address(source_labels: dict, text: str):
    """The business's own address: (start, end) of the best candidate, or None.

    Preference: an address on a line labelled as the business address, then a
    free-standing address block (letterhead, signature, statement header).
    Addresses inside a sentence are left alone - they need a reader, not a regex.
    Addresses labelled as someone else's (agent, mailing, former...) are skipped.
    """
    labelled, free_standing = [], []
    for match in _ADDRESS.finditer(text):
        line_start, _ = _line_of(text, match.start())
        _, line_end = _line_of(text, match.end())
        before = text[line_start:match.start()]
        after = text[match.end():line_end].strip(" \t-–—|·,")
        if after and not _PHONE.fullmatch(after):
            continue                                   # followed by more words: a sentence
        if before.strip():
            own = re.fullmatch(r"[ \t]*([^:\n]{1,60}):[ \t]*", before)
            if not own:
                continue                               # preceded by words: a sentence
            label = _clean_label(own.group(1))[0]
        else:
            label = _label_governing(text, match.start())
        if label is None:
            free_standing.append(match.span())
        elif source_labels.get(label) == "address" or classify_label(label) == "address":
            labelled.append(match.span())
    return (labelled or free_standing or [None])[0]


def _find_name(source_type: str, text: str, address_span) -> Optional[tuple[int, int]]:
    """A business name that carries no label. Tried in order:
    the defendant of a court caption; the first line ending in a legal suffix
    ('... LLC'); the first line of a directory listing; the line above the
    address block."""
    def trimmed(start: int, end: int) -> tuple[int, int]:
        raw = text[start:end]
        start += len(raw) - len(raw.lstrip())
        end -= len(raw) - len(raw.rstrip())
        role = _ROLE_PREFIX.match(text[start:end])
        return (start + role.end() if role else start), end

    def plain(start: int, end: int) -> bool:
        line = text[start:end].strip()
        return bool(line) and ":" not in line and len(line.split()) <= 10 and not line[0] in "%(\"'"

    if source_type == "court_record":
        versus = _VERSUS.search(text)
        if versus:
            rest = text[versus.end():]
            offset = versus.end() + len(rest) - len(rest.lstrip())
            start, end = _line_of(text, offset)
            role = _PARTY_ROLE.search(text[start:end])
            return trimmed(start, start + role.start() if role else end)
        caption = _CAPTION.search(text)
        return caption.span(1) if caption else None

    lines = [m.span() for m in re.finditer(r"[^\n]+", text)]
    for start, end in lines:
        s, e = trimmed(start, end)
        if plain(s, e) and _ENTITY_SUFFIX.search(text[s:e]):
            return s, e
    if source_type == "directory" and lines and plain(*lines[0]):
        return trimmed(*lines[0])
    if address_span:
        above = [span for span in lines if span[1] < address_span[0]]
        if above and plain(*above[-1]) and not re.search(r"\d", text[above[-1][0]:above[-1][1]]):
            return trimmed(*above[-1])
    return None


def extract(source_type: str, raw_text: str) -> tuple[Mention, list[ExtractedClaim]]:
    """Read one document. Three passes, each only filling what is still missing:

      1. labelled lines ('Entity Name: ...'), using the source's own label
         table, then the general vocabulary (`classify_label`);
      2. unlabelled layout: address blocks, a name line, a lone tax id or phone;
      3. nothing else. Free text is left for investigation.
    """
    labels = LABELS.get(source_type, {})
    mention = Mention()
    claims: list[ExtractedClaim] = []
    document_period = _DOCUMENT_PERIOD.search(raw_text)
    address_span: Optional[tuple[int, int]] = None

    def claim(attribute: str, period: str, start: int, end: int) -> bool:
        quote = raw_text[start:end]
        value = normalize_value(attribute, quote)
        if value is None:
            return False                   # unparseable: no claim rather than a guessed one
        claims.append(ExtractedClaim(attribute, period, value.text, value.number,
                                     start, end, quote))
        return True

    def set_name(start: int, end: int) -> None:
        mention.name_raw = raw_text[start:end]
        mention.name_norm = normalize_name(mention.name_raw)
        claim("legal_name", "", start, end)

    def set_address(start: int, end: int) -> None:
        nonlocal address_span
        addr = parse_address(raw_text[start:end])
        if addr:
            address_span = (start, end)
            mention.address_norm, mention.street_num = addr.norm, addr.street_num
            mention.street, mention.zip, mention.state = addr.street, addr.zip, addr.state
            claim("address", "", start, end)

    # ---- pass 1: labelled lines ------------------------------------------------
    for line in _LINE.finditer(raw_text):
        label, period = _clean_label(line.group(1))
        known = labels.get(label)
        field = known or classify_label(label)
        if field is None:
            continue
        start, end = line.span(2)
        value = raw_text[start:end]

        # Identity fields: the FIRST occurrence in a document wins.
        if field == "name":
            if mention.name_norm is None:
                set_name(start, end)
        elif field == "tax_id":
            found = _TAX_ID.search(value)
            mention.tax_id = mention.tax_id or normalize_tax_id(found.group(0) if found else value)
        elif field == "phone":
            found = _PHONE.search(value)
            mention.phone = mention.phone or normalize_phone(found.group(0) if found else value)
        elif field == "address":
            if mention.address_norm is None:
                parsed = parse_address(value)
                complete = parsed is not None and parsed.zip is not None
                if complete or known:              # a whole address, or this source's own label
                    set_address(start, end)
        elif field == "incorporation_date":
            token = _DATE.search(value)            # '03/05/1996 (restated)' -> the date itself
            if token:
                claim(field, "", start + token.start(), start + token.end())
        elif field in ("annual_revenue", "annual_deposits"):
            token = _AMOUNT.search(value)
            if not period and document_period:
                period = f"FY{document_period.group(1)}"
            if token:
                claim(field, period, start + token.start(), start + token.end())
        else:
            claim(field, period, start, end)

    # ---- pass 2: layout without labels -----------------------------------------
    if mention.address_norm is None:
        found_address = _find_address(labels, raw_text)
        if found_address:
            set_address(*found_address)
    if mention.name_norm is None:
        found_name = _find_name(source_type, raw_text, address_span)
        if found_name and found_name[1] > found_name[0]:
            set_name(*found_name)
    if mention.tax_id is None:                     # only if the document shows exactly one
        tax_ids = {normalize_tax_id(m.group(0)) for m in _TAX_ID.finditer(raw_text)}
        if len(tax_ids) == 1:
            mention.tax_id = tax_ids.pop()
    if mention.phone is None:
        phones = {normalize_phone(m.group(0)) for m in _PHONE.finditer(raw_text)} - {None}
        if len(phones) == 1:
            mention.phone = phones.pop()
    return mention, claims
