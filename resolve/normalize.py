"""Normalizers: turn messy text into values that can be compared.

Everything here is a pure function of its input string. If two raw strings
should count as "the same value", they must normalize to the same output.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from . import config
from .config import ATTRIBUTES

# ---------------------------------------------------------------- names ----
LEGAL_SUFFIXES = {
    "llc", "inc", "incorporated", "corp", "corporation", "co", "company",
    "ltd", "limited", "lp", "llp", "pllc", "pc",
}


def normalize_name(raw: str) -> str:
    """'ACME Plumbing & Heating, L.L.C.' -> 'acme plumbing and heating'."""
    s = raw.lower().replace("&", " and ")
    s = s.replace(".", "")                     # 'l.l.c.' -> 'llc'
    s = re.sub(r"[^a-z0-9 ]+", " ", s)          # other punctuation -> space
    tokens = s.split()
    if tokens and tokens[0] == "the":
        tokens = tokens[1:]
    core = list(tokens)
    while core and core[-1] in LEGAL_SUFFIXES:  # strip trailing legal suffixes only
        core.pop()
    return " ".join(core or tokens)             # never return '' for a name like 'Co'


def legal_form(raw: Optional[str]) -> Optional[str]:
    """'Harbor Marine, L.L.C.' -> 'llc'; 'Harbor Marine Inc.' -> 'corporation';
    None when the name states no legal form (most directory listings)."""
    if not raw:
        return None
    tokens = re.sub(r"[^a-z0-9 ]+", " ", raw.lower().replace(".", "")).split()
    if tokens[-3:] == ["limited", "liability", "company"]:
        return "llc"
    for token in reversed(tokens[-2:]):
        if token in config.LEGAL_FORM_FAMILIES:
            return config.LEGAL_FORM_FAMILIES[token]
    return None


# ---------------------------------------------------------- identifiers ----
def normalize_tax_id(raw: str) -> Optional[str]:
    """'12-3456789' -> '123456789'. Anything that is not 9 digits is rejected."""
    digits = re.sub(r"\D", "", raw)
    return digits if len(digits) == 9 else None


def normalize_phone(raw: str) -> Optional[str]:
    """'(217) 555-0134' / '+1 217.555.0134' -> '2175550134'."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


# ------------------------------------------------------------ addresses ----
ADDRESS_ABBREVIATIONS = {
    "street": "st", "avenue": "ave", "boulevard": "blvd", "road": "rd",
    "drive": "dr", "lane": "ln", "court": "ct", "highway": "hwy",
    "parkway": "pkwy", "place": "pl", "suite": "ste", "apartment": "apt",
    "north": "n", "south": "s", "east": "e", "west": "w",
}
UNIT_WORDS = {"ste", "unit", "apt"}
# Field labels that can sit inside an address written over several form fields.
_FIELD_LABEL = re.compile(r"\b(?:city_state_zip|city|state|zip code|zip|street)[ \t]*:")


@dataclass(frozen=True)
class Address:
    norm: str                   # comparable form, unit removed
    street_num: Optional[str]
    street: Optional[str]       # everything between the number and the state
    state: Optional[str]
    zip: Optional[str]


US_STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca",
    "colorado": "co", "connecticut": "ct", "delaware": "de", "florida": "fl", "georgia": "ga",
    "hawaii": "hi", "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "mississippi": "ms",
    "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv", "new hampshire": "nh",
    "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or", "pennsylvania": "pa",
    "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", "tennessee": "tn",
    "texas": "tx", "utah": "ut", "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
}
# 'duluth minnesota 55811' -> 'duluth mn 55811'. Only directly before the zip,
# so 'washington blvd' stays a street. Longest names first ('west virginia').
_STATE_NAME = re.compile(
    r"\b(" + "|".join(sorted(US_STATES, key=len, reverse=True)) + r")(?=\s+\d{5}\b)")
# The label that may start the second line of an address split over two fields:
# 'City/State/ZIP ........ NEWARK NJ 07105', '2.2 City / State / ZIP: ...'
CONTINUATION_LABEL = (r"(?:\d+(?:\.\d+)*[ \t]+)?[A-Za-z_][A-Za-z_ /]{0,26}?[ \t]*"
                      r"(?::|\.{2,}|\|)[ .\t]*")
_CONTINUATION_LABEL = re.compile(r"\n[ \t]*" + CONTINUATION_LABEL)


def parse_address(raw: str) -> Optional[Address]:
    """'4821 Maple Street, Suite 210, Dayton, OH 45402-1234'
       -> norm '4821 maple st dayton oh 45402', street_num '4821', zip '45402'.

    The unit ('Suite 210') is dropped: sources include it too inconsistently
    for it to be a reliable part of the comparison. Known simplification.
    """
    s = _CONTINUATION_LABEL.sub("\n", raw).lower()
    s = re.sub(r"(\d{5})-\d{4}\b", r"\1", s)    # zip+4 -> zip
    s = _FIELD_LABEL.sub(" ", s)                 # 'city: akron  state: oh' -> 'akron oh'
    s = s.replace("#", " ste ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)           # punctuation and line breaks -> space
    s = _STATE_NAME.sub(lambda m: US_STATES[m.group(1)], " ".join(s.split()))
    tokens = [ADDRESS_ABBREVIATIONS.get(t, t) for t in s.split()]
    if tokens and tokens[-1] == "usa":
        tokens.pop()

    kept: list[str] = []
    i = 0
    while i < len(tokens):
        if tokens[i] in UNIT_WORDS and i + 1 < len(tokens):
            i += 2                               # skip 'ste' and its number
            continue
        kept.append(tokens[i])
        i += 1
    if not kept:
        return None

    zip_code = kept[-1] if re.fullmatch(r"\d{5}", kept[-1]) else None
    body = kept[:-1] if zip_code else kept
    state = body[-1] if body and re.fullmatch(r"[a-z]{2}", body[-1]) else None
    if state:
        body = body[:-1]
    street_num = body[0] if body and body[0].isdigit() else None
    street = " ".join(body[1:] if street_num else body) or None
    return Address(" ".join(kept), street_num, street, state, zip_code)


# ---------------------------------------------------------------- money ----
_MONEY = re.compile(
    r"\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(k|thousand|m|mm|million|b|billion)?"
)
_MULTIPLIER = {None: 1, "k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6,
               "million": 1e6, "b": 1e9, "billion": 1e9}


def parse_money(raw: str) -> Optional[float]:
    """'$1,250,000' -> 1250000.0 ; '$1.25M' -> 1250000.0 ; '850K' -> 850000.0."""
    m = _MONEY.fullmatch(raw.strip().lower())
    if not m:
        return None
    return float(m.group(1).replace(",", "")) * _MULTIPLIER[m.group(2)]


# ---------------------------------------------------------------- dates ----
_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y", "%b. %d, %Y")


def parse_date(raw: str) -> Optional[date]:
    """Accepts 2011-03-15, 03/15/2011, March 15, 2011, Mar 15, 2011."""
    s = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


# --------------------------------------------------------------- status ----
# Registries word the same three states in many ways ('In Existence',
# 'Current-Active', 'Voluntarily Dissolved', 'Not in Good Standing').
# Checked in this order, because 'inactive' contains 'active'.
_STATUS_WORDS = (
    ("suspended", ("suspended", "delinquent", "forfeited", "revoked", "not in good standing")),
    ("dissolved", ("dissolved", "inactive", "terminated", "withdrawn", "cancelled", "canceled")),
    ("active", ("active", "good standing", "in existence", "current")),
)


def normalize_status(raw: str) -> Optional[str]:
    text = " ".join(re.sub(r"[^a-z ]+", " ", raw.lower()).split())
    for status, words in _STATUS_WORDS:
        if any(re.search(rf"\b{w}\b", text) for w in words):
            return status
    return None


# ------------------------------------------------ one entry point per claim --
@dataclass(frozen=True)
class NormValue:
    text: str                    # canonical comparable string, always present
    number: Optional[float]      # set for numeric attributes


def normalize_value(attribute: str, raw: str) -> Optional[NormValue]:
    """Normalize the raw text of a claim according to its attribute's type.

    Returns None when the text cannot be interpreted; the caller must then
    refuse to create a claim rather than guess.
    """
    value_type = ATTRIBUTES[attribute].value_type
    if value_type == "name":
        name = normalize_name(raw)
        return NormValue(name, None) if name else None
    if value_type == "address":
        addr = parse_address(raw)
        return NormValue(addr.norm, None) if addr else None
    if value_type == "status":
        status = normalize_status(raw)
        return NormValue(status, None) if status else None
    if value_type == "date":
        d = parse_date(raw)
        return NormValue(d.isoformat(), None) if d else None
    if value_type == "money":
        amount = parse_money(raw)
        return NormValue(f"{amount:.2f}", amount) if amount is not None else None
    raise ValueError(f"unknown value type {value_type!r} for attribute {attribute!r}")
