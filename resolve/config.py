"""Every tunable number in Resolve lives in this file.

If you want to change how the system behaves, this is the first place to look.
Algorithm modules import from here and contain no magic numbers of their own.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


# --------------------------------------------------------------------------
# Attributes: what we extract claims about, and what disagreement means.
# --------------------------------------------------------------------------
class AttrKind(str, Enum):
    IMMUTABLE = "IMMUTABLE"  # can never legitimately change (incorporation date)
    MUTABLE = "MUTABLE"      # can change over time (address, status, name)
    PERIODIC = "PERIODIC"    # one value per period (revenue for FY2024)


@dataclass(frozen=True)
class AttributeSpec:
    kind: AttrKind
    value_type: str                 # name | address | status | date | money
    numeric_tolerance: float = 0.0  # relative; two numbers this close are "the same"


ATTRIBUTES: dict[str, AttributeSpec] = {
    "legal_name": AttributeSpec(AttrKind.MUTABLE, "name"),
    "address": AttributeSpec(AttrKind.MUTABLE, "address"),
    "business_status": AttributeSpec(AttrKind.MUTABLE, "status"),
    "incorporation_date": AttributeSpec(AttrKind.IMMUTABLE, "date"),
    "annual_revenue": AttributeSpec(AttrKind.PERIODIC, "money", numeric_tolerance=0.05),
    "annual_deposits": AttributeSpec(AttrKind.PERIODIC, "money", numeric_tolerance=0.02),
}

# --------------------------------------------------------------------------
# Source authority: how much we trust a source type FOR A GIVEN ATTRIBUTE.
# 0 = worthless, 1 = definitive. "_default" applies to unlisted attributes.
# These are judgment calls, written down so they can be argued with.
# --------------------------------------------------------------------------
SOURCE_AUTHORITY: dict[str, dict[str, float]] = {
    # State business registry: the legal record of the entity itself.
    "registry": {"_default": 0.90, "legal_name": 0.95, "incorporation_date": 0.95,
                 "business_status": 0.95, "address": 0.80},
    # Tax transcript: authoritative for filed financials.
    "tax_transcript": {"_default": 0.60, "annual_revenue": 0.90, "legal_name": 0.85,
                       "address": 0.70},
    # Bank statement: authoritative for what moved through the account.
    "bank_statement": {"_default": 0.50, "annual_deposits": 0.95, "legal_name": 0.70,
                       "address": 0.60},
    # Loan application: self-reported by the party with an incentive to look good.
    "application": {"_default": 0.40},
    # Third-party web directory: scraped, frequently stale.
    "directory": {"_default": 0.30},
}
UNKNOWN_SOURCE_AUTHORITY = 0.20

# Source types whose content is typed in by the business itself. Two
# applications filed through two different portals are NOT independent
# evidence: the same person wrote both. They count as one origin.
SELF_REPORTED_SOURCE_TYPES = {"application"}


def authority(source_type: str, attribute: str) -> float:
    table = SOURCE_AUTHORITY.get(source_type)
    if table is None:
        return UNKNOWN_SOURCE_AUTHORITY
    return table.get(attribute, table["_default"])


# --------------------------------------------------------------------------
# Reconciliation
# --------------------------------------------------------------------------
# A value needs at least this much independent support to be called RESOLVED.
# One application (0.40) is below it; application + directory (0.70) is above.
MIN_SUPPORT = 0.50
# The best-supported value must beat the runner-up by this factor.
RESOLUTION_MARGIN = 1.5
# For MUTABLE attributes a claim loses half its weight per this many days of age
# (age is measured relative to the newest claim in the group, never "today").
RECENCY_HALF_LIFE_DAYS = 365
# Sources at or above this are "authoritative". Two authoritative sources
# disagreeing on an IMMUTABLE attribute suggests the records were wrongly merged.
AUTHORITATIVE = 0.80

# --------------------------------------------------------------------------
# Entity resolution
# --------------------------------------------------------------------------
# Blocking keys shared by more records than this are ignored (too common to be
# useful, quadratic to compare).
MAX_BLOCK_SIZE = 50

# Pair-score weights (log-odds style: positive = evidence for "same business").
W_TAX_ID_EQUAL = 12.0
W_TAX_ID_DIFFERENT = -12.0
W_TAX_ID_NEAR = 0.0            # differ by one digit / one swap: probably a typo, prove nothing
W_PHONE_EQUAL = 4.0
W_PHONE_DIFFERENT = -1.0
W_ADDRESS_EQUAL = 4.0
W_ADDRESS_SAME_ZIP = -1.0      # same zip, different premises
W_ADDRESS_DIFFERENT = -2.0     # mild: businesses do move
ADDRESS_STREET_SIMILARITY = 0.80

# (minimum name similarity, weight) — first row that applies wins.
NAME_LEVELS: list[tuple[float, float]] = [
    (0.97, 5.0),   # effectively identical
    (0.88, 3.0),   # typo-level difference
    (0.75, 0.0),   # related wording; proves nothing
    (0.60, -2.0),
    (0.00, -5.0),  # clearly different names
]

MATCH_THRESHOLD = 7.0     # score >= this  -> same business
POSSIBLE_THRESHOLD = 3.0  # score >= this  -> kept for review, never auto-merged
