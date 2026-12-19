"""Claim extraction: raw document text -> identity fields + claims with spans.

A document is first read as STRUCTURE: a list of (label, value) fields, however
the source happened to lay them out -

    Entity Name: Harbor Ridge LLC          label, colon, value
    1.1 Legal name ........ Harbor Ridge   dot leaders, section numbers
    Business Name | Harbor Ridge LLC       pipes
    Legal Name       Harbor Ridge LLC      aligned columns
    ENTITY NAME      STATUS                a header row above
    HARBOR RIDGE LLC Active                its value row

Only then is a label interpreted: by the source type's own table, then by the
general vocabulary in `classify_label`. Every extracted claim remembers exactly
where in the text it came from (span_start, span_end), so it can be checked:

    raw_text[claim.span_start:claim.span_end] == claim.quote

Lines whose label we do not recognise (free-text notes, for example) are left
alone. Interpreting those is the job of the AI investigation harness.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from rapidfuzz import fuzz

from . import config
from .normalize import (CONTINUATION_LABEL, US_STATES, normalize_name, normalize_phone,
                        normalize_tax_id, normalize_value, parse_address)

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
                     "form", "user", "first", "last", "case", "matter", "docket", "caption",
                     "product", "preparer", "notary", "spouse", "creditor", "lender", "payee",
                     "payor", "recipient", "addressee", "affiliate", "affiliates", "parent"}
_NAME_LABELS = {"name", "business", "company", "applicant", "borrower", "taxpayer", "merchant",
                "account holder", "defendant", "debtor", "judgment debtor", "respondent"}
_ADDRESS_WORDS = {"address", "office", "location", "domicile", "premises", "street"}
_NOT_AN_ADDRESS = _NOT_THE_BUSINESS | {"mailing", "email", "e", "web", "website", "billing",
                                       "change", "changed", "history",
                                       "property", "collateral", "ip", "report", "status"}
_TAX_ID_PHRASES = ("tax id", "taxpayer id", "tax identification", "employer identification",
                   "fed id", "federal id", "federal tax", "tax no")
_PHONE_WORDS = {"phone", "telephone", "tel", "mobile", "cell"}
_FOUNDING_PHRASES = ("formation", "formed", "incorporation", "incorporated", "original filing",
                     "initial filing", "registration date", "creation date", "date established",
                     "date organized")
_NOT_FOUNDING = {"dissolution", "dissolved", "inactive", "report", "request", "expiration",
                 "renewal", "due", "last", "amended"}
_STATUS_LABELS = {"status", "entity status", "business status", "standing", "current status"}
_REVENUE_PHRASES = ("gross receipts", "revenue", "gross sales", "annual sales", "total sales")
_NOT_ACTUAL_REVENUE = {"rent", "rents", "projected", "estimated", "forecast", "expected", "target"}


# 'File No.', 'Filing ID', 'SosId', 'Entity Number': the number a state registry
# gives a legal entity. One entity has one; two different ones are two entities.
_REGISTRY_ID_SUBJECT = {"file", "filing", "entity", "charter", "sosid", "sos", "registration",
                        "registry", "control", "corporate"}
_REGISTRY_ID_NOUN = {"no", "number", "num", "id", "sosid"}
_NOT_A_REGISTRY_ID = {"agent", "case", "court", "account", "application", "loan", "invoice",
                      "microfilm", "document", "phone", "type", "status", "date", "name"}
REGISTRY_ID_SOURCES = {"registry", "application"}      # a court's 'file no.' is a case number


def classify_label(label: str) -> Optional[str]:
    """Which field does a label name? `label` is lower-case words, no punctuation."""
    words = set(label.split())
    if words & {"ein", "fein", "tin"} or any(p in label for p in _TAX_ID_PHRASES):
        return "tax_id"
    if (words & _REGISTRY_ID_SUBJECT and words & _REGISTRY_ID_NOUN
            and not words & _NOT_A_REGISTRY_ID and len(words) <= 4):
        return "registry_id"
    if words & _PHONE_WORDS and not words & (_NOT_THE_BUSINESS | {"fax"}):
        return "phone"
    if (label in _NAME_LABELS or "name" in words) and not words & _NOT_THE_BUSINESS:
        return "name"          # 'entity name', 'legal name of business', 'name shown on return'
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

# The ways a line can separate a label from its value, tried in this order.
_COLON = re.compile(r"([^:\n]{1,60}):[ \t]*(\S.*?)[ \t]*")
_DOT_LEADER = re.compile(r"(.{2,60}?)[ \t]*\.{3,}[ \t]*(\S.*?)[ \t]*")
_PIPE = re.compile(r"([^|\n]{2,60}?)[ \t]*\|[ \t]*(\S.*?)[ \t]*")
_CELL = re.compile(r"\S+(?: \S+)*")       # table cells: text separated by 2+ spaces
# 'Name: Kestrel Ridge LLC        Filing ID: 2017-000761204': a second pair on the line
_NEXT_PAIR = re.compile(r"[ \t]{2,}(?=[^:\n]{1,40}:[ \t]+\S)")
# 'Tamarack Precision Co. (f/k/a Tamarack Tool & Die)': an alias is not part of the name
_ALIAS = re.compile(r"[ \t]*[,(]?[ \t]*(?:\b(?:f/k/a|fka|formerly|d/b/a|dba|a/k/a|aka)\b|"
                    r"\bdoing business as\b)", re.IGNORECASE)
_MAX_LABEL_WORDS = 5
# '1.1 Legal name', '4) Phone', 'Line 1a Gross receipts': numbering is not part of a label
_NUMBERING = re.compile(r"^[ \t]*(?:line[ \t]+\d+[a-z]?|\d+\.\d+(?:\.\d+)*|\d+[.)])[ \t]+")
# A year anywhere in a label names the period: 'annual revenue (fy2024)', '2024 gross receipts'
_PERIOD = re.compile(r"\(?\b(?:fy\s*|tax year\s*|ty\s*)?((?:19|20)\d{2})\b\)?")
# ...or the whole document states its period once: 'Tax Period Ending: Dec. 31, 2024'
_DOCUMENT_PERIOD = re.compile(
    r"(?:tax period|tax year|fiscal year|period ending|year ended)[^\n]{0,30}?\b((?:19|20)\d{2})\b",
    re.IGNORECASE)

# A postal address, on one line or broken over two (the second line may start
# with a field label such as 'City:').
_ADDRESS = re.compile(r"""
    (?:(?<![\w/$.,-])\d{1,6}[ \t]+                    # street number
       (?:[A-Za-z0-9.'\#&-]+[ \t]*){1,7}?              # street words, same line
      |(?<![\w/$.,-])P\.?[ \t]?O\.?[ \t]+Box[ \t]+\d+) # or a post-office box
    (?:,[ \t]*(?:suite|ste|unit|apt|floor|fl|bldg|rm)\.?[ \t]*[\w-]+)?
    (?:[ \t]*[,·|][ \t]*|[ \t]*\n[ \t]*(?:%s)?)       # ', ' or a new line (maybe labelled)
    [A-Za-z][A-Za-z .'-]{1,28}?                        # city
    (?:,?[ \t]+|[ \t]+state:[ \t]*)(?:[A-Za-z]{2}|%s)  # state, abbreviated or spelled out
    (?:,?[ \t]+|[ \t]+zip:[ \t]*)\d{5}(?:-\d{4})?      # zip
    (?:,[ \t]*USA)?
    """ % (CONTINUATION_LABEL.replace(" ", r"\x20"),
           "|".join(name.replace(" ", r"[ \t]+") for name in sorted(US_STATES, key=len, reverse=True))),
    re.VERBOSE | re.IGNORECASE)
# 'Fed. ID 41 1583302', 'EIN 93-2217645': a tax id named in running text
_TAX_ID_NAMED = re.compile(
    r"\b(?:f?ein|tin|tax[ \t]+id(?:entification)?|fed(?:eral|\.)?[ \t]+(?:tax[ \t]+)?id|"
    r"employer[ \t]+identification)[^\n\d]{0,24}(\d{2}[- ]?\d{7})(?![\d-])", re.IGNORECASE)
_DECORATION = re.compile(r"[^\w(]+")       # bullets, icons, rules in front of a value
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
    registry_id: Optional[str] = None       # the state registry's file number
    registered_year: Optional[int] = None   # year of formation, as a REGISTRY states it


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
    label = _NUMBERING.sub("", label)
    label = re.sub(r"(?<=[a-z])0|0(?=[a-z])", "o", label)      # scanned text: '0ffice'
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", label).split()), period


def _is_label(source_labels: dict, raw_label: str) -> bool:
    """May this text be the label of a line that has no colon? Only a short
    phrase without numbers whose meaning we know - anything else is prose."""
    label = _clean_label(raw_label)[0]
    return (0 < len(label.split()) <= _MAX_LABEL_WORDS and not re.search(r"\d", label)
            and (label in source_labels or classify_label(label) is not None))


def _split_trailing(source_labels: dict, text: str, start: int, end: int):
    """'Castellano Paving, Inc.        Tax ID 23-2991405': a value followed, after
    a gap, by another labelled value that has no colon. Returns the pieces as
    (label or None, start, end); the first piece is the value itself."""
    pieces: list[tuple[Optional[str], int, int]] = []
    label: Optional[str] = None
    piece_start = start
    for gap in re.finditer(r"[ \t]{2,}", text[start:end]):
        cell = text[start + gap.end():end]
        words = cell.split(" ")
        for count in (3, 2, 1):                             # the longest label that fits
            prefix = " ".join(words[:count])
            rest = cell[len(prefix):].lstrip()
            if (len(words) > count and _is_label(source_labels, prefix)
                    and re.search(r"\d", rest.split("  ")[0])):
                pieces.append((label, piece_start, start + gap.start()))
                label = prefix
                piece_start = end - len(rest)
                break
    pieces.append((label, piece_start, end))
    return pieces


def fields(source_labels: dict, text: str):
    """Read a document as structure: yield (label, value_start, value_end, row)
    for every line that separates a label from a value, whatever the layout.
    `row` is None, or a number shared by the cells of one table row - a table
    row describes ONE thing, which need not be the document's subject."""
    lines = [m.span() for m in re.finditer(r"[^\n]+", text)]
    used_as_values: set[int] = set()
    for index, (start, end) in enumerate(lines):
        if index in used_as_values:
            continue
        line = text[start:end]
        if _COLON.fullmatch(line):                          # Label: value   [Label: value ...]
            cuts = [0] + [gap.end() for gap in _NEXT_PAIR.finditer(line)] + [len(line)]
            for a, b in zip(cuts, cuts[1:]):
                colon = _COLON.fullmatch(line, a, b)
                if colon:
                    pieces = _split_trailing(source_labels, text, start + colon.start(2),
                                             start + colon.end(2))
                    for label, piece_start, piece_end in pieces:
                        yield label or colon.group(1), piece_start, piece_end, None
            continue
        separated = _DOT_LEADER.fullmatch(line) or _PIPE.fullmatch(line)
        if separated:                                       # Label ..... value / Label | value
            if _is_label(source_labels, separated.group(1)):
                yield (separated.group(1), start + separated.start(2),
                       start + separated.end(2), None)
            continue
        cells = [c.span() for c in _CELL.finditer(line)]
        if len(cells) < 2:
            continue
        texts = [line[a:b] for a, b in cells]
        header = ((len(cells) >= 3 and not re.search(r"\d", line))
                  or all(_is_label(source_labels, t) for t in texts))
        below = lines[index + 1] if index + 1 < len(lines) else None
        if header and below and text.count("\n", end, below[0]) == 1:
            # a header row: each label's value is the cell under it in the next line
            used_as_values.add(index + 1)
            values = [c.span() for c in _CELL.finditer(text[below[0]:below[1]])]
            for column, (a, _) in enumerate(cells):
                right = cells[column + 1][0] if column + 1 < len(cells) else len(line) + 10_000
                under = [v for v in values if a - 1 <= v[0] < right - 1]
                if under:
                    yield texts[column], below[0] + under[0][0], below[0] + under[0][1], index
        elif _is_label(source_labels, texts[0]):            # Label      value
            yield texts[0], start + cells[1][0], start + cells[1][1], None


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
        if _DECORATION.fullmatch(before) or not before:
            label = _label_governing(text, match.start())   # nothing, or a bullet / icon
        else:
            own = re.fullmatch(r"[ \t]*(.{1,60}?)[ \t]*(?::|\.{3,}|\|)?[ \t]*", before)
            label = _clean_label(own.group(1))[0] if own else ""
            if ":" not in before and len(label.split()) > _MAX_LABEL_WORDS - 1:
                continue                               # preceded by words: a sentence
            if source_labels.get(label) != "address" and classify_label(label) != "address":
                continue                               # someone else's, or not a label at all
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
        decoration = _DECORATION.match(raw)             # '★ Calloway Mechanical'
        start += decoration.end() if decoration else 0
        end -= len(raw) - len(raw.rstrip())
        role = _ROLE_PREFIX.match(text[start:end])
        return (start + role.end() if role else start), end

    def plain(start: int, end: int) -> bool:
        line = text[start:end].strip()
        return (bool(line) and ":" not in line and len(line.split()) <= 10
                and not line[0] in "%(\"'" and not re.search(r"[•·|]|\.{3}|\s{3}", line))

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
        # a letterhead: the name stands above the address, perhaps with a
        # tagline ('Medicine • Surgery • Dentistry') in between
        above = [span for span in lines if span[1] < address_span[0]]
        for span in reversed(above[-2:]):
            if plain(*span) and not re.search(r"\d", text[span[0]:span[1]]):
                return trimmed(*span)
            if not re.search(r"[•·|]", text[span[0]:span[1]]):
                break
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
        alias = _ALIAS.search(raw_text, start + 1, end)
        end = alias.start() if alias else end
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
    def field_of(raw_label: str) -> Optional[str]:
        label = _clean_label(raw_label)[0]
        return labels.get(label) or classify_label(label)

    found_fields = list(fields(labels, raw_text))
    rows_about_someone_else: set[int] = set()
    tax_id_position: Optional[int] = None
    for raw_label, start, end, row in found_fields:
        # A table row describes one thing. If the row names a business and the
        # document has already named a DIFFERENT one, the row is about someone
        # else (an affiliate, an officer's other company): none of it is ours.
        if row is not None and row not in rows_about_someone_else and mention.name_norm:
            named = [normalize_name(raw_text[s:e]) for other_label, s, e, r in found_fields
                     if r == row and field_of(other_label) == "name"]
            if named and all(fuzz.token_sort_ratio(n, mention.name_norm) / 100.0
                             < config.MATCH_MIN_NAME_SIMILARITY for n in named):
                rows_about_someone_else.add(row)
        if row in rows_about_someone_else:
            continue
        label, period = _clean_label(raw_label)
        known = labels.get(label)
        field = known or classify_label(label)
        if field is None:
            continue
        value = raw_text[start:end]

        # Identity fields: the FIRST occurrence in a document wins.
        if field == "name":
            if mention.name_norm is None:
                set_name(start, end)
        elif field == "tax_id":
            found = _TAX_ID.search(value)
            if mention.tax_id is None:
                mention.tax_id = normalize_tax_id(found.group(0) if found else value)
                tax_id_position = start if mention.tax_id else None
        elif field == "phone":
            found = _PHONE.search(value)
            mention.phone = mention.phone or normalize_phone(found.group(0) if found else value)
        elif field == "registry_id":
            if mention.registry_id is None and source_type in REGISTRY_ID_SOURCES:
                number = re.sub(r"[^A-Z0-9]", "", value.split()[0].upper()).lstrip("0")
                if len(number) >= 4 and re.search(r"\d", number):
                    mention.registry_id = number
        elif field == "address":
            if mention.address_norm is None:
                block = _ADDRESS.match(raw_text, start)    # may continue on the next line
                parsed = parse_address(value)
                complete = parsed is not None and parsed.zip is not None
                if block and not complete:
                    set_address(*block.span())
                elif complete or known:            # a whole address, or this source's own label
                    set_address(start, end)
        elif field == "incorporation_date":
            token = _DATE.search(value)            # '03/05/1996 (restated)' -> the date itself
            if token and claim(field, "", start + token.start(), start + token.end()):
                if source_type == "registry" and mention.registered_year is None:
                    mention.registered_year = int(claims[-1].value_norm[:4])
        elif field in ("annual_revenue", "annual_deposits"):
            token = _AMOUNT.search(value)
            if not period and document_period:
                period = f"FY{document_period.group(1)}"
            if token:
                claim(field, period, start + token.start(), start + token.end())
        else:
            claim(field, period, start, end)

    # A tax id decides a merge by itself, so a wrong one is the worst mistake
    # this module can make. If the document states a DIFFERENT tax id before
    # the one a label gave us, we do not know whose is whose: take neither.
    if mention.tax_id and tax_id_position is not None:
        earlier = {normalize_tax_id(m.group(m.lastindex or 0))
                   for pattern in (_TAX_ID, _TAX_ID_NAMED)
                   for m in pattern.finditer(raw_text, 0, tax_id_position)} - {None}
        if earlier - {mention.tax_id}:
            mention.tax_id = None

    # ---- pass 2: layout without labels -----------------------------------------
    if mention.address_norm is None:
        found_address = _find_address(labels, raw_text)
        if found_address:
            set_address(*found_address)
    if mention.name_norm is None:
        found_name = _find_name(source_type, raw_text, address_span)
        if found_name and found_name[1] > found_name[0]:
            set_name(*found_name)
    # lines of table rows that are about someone else are not ours to read
    foreign = [_line_of(raw_text, start) for _label, start, _end, row in found_fields
               if row in rows_about_someone_else]

    def ours(match: re.Match) -> bool:
        return not any(a <= match.start() < b for a, b in foreign)

    if mention.tax_id is None and tax_id_position is None:   # only if the document shows exactly one
        tax_ids = ({normalize_tax_id(m.group(0)) for m in _TAX_ID.finditer(raw_text) if ours(m)}
                   | {normalize_tax_id(m.group(1)) for m in _TAX_ID_NAMED.finditer(raw_text)
                      if ours(m)})
        if len(tax_ids) == 1:
            mention.tax_id = tax_ids.pop()
    if mention.phone is None:
        phones = {normalize_phone(m.group(0)) for m in _PHONE.finditer(raw_text) if ours(m)} - {None}
        if len(phones) == 1:
            mention.phone = phones.pop()
    return mention, claims
