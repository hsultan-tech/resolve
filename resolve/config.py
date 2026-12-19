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
    # Court filing: reliable about the case, weak about the business's details.
    "court_record": {"_default": 0.60, "address": 0.50},
    # Letter / email / notice written by the business: self-reported.
    "correspondence": {"_default": 0.40},
}
UNKNOWN_SOURCE_AUTHORITY = 0.20

# Source types whose content is typed in by the business itself. Two
# applications filed through two different portals are NOT independent
# evidence: the same person wrote both. They count as one origin.
SELF_REPORTED_SOURCE_TYPES = {"application", "correspondence"}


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

# --------------------------------------------------------------------------
# Investigation (the only place a language model is used)
# --------------------------------------------------------------------------
# Hard limits on one investigation. Whichever is hit first ends the run.
INVESTIGATION_MAX_STEPS = 8            # model turns
INVESTIGATION_MAX_TOOL_CALLS = 20
INVESTIGATION_MAX_TOTAL_TOKENS = 80_000   # input + output, summed over turns
INVESTIGATION_MAX_INVALID_CALLS = 3    # malformed / forbidden tool calls tolerated
INVESTIGATION_MAX_MODEL_ERRORS = 2     # adapter failures retried
INVESTIGATION_TIMEOUT_SECONDS = 180
INVESTIGATION_MAX_PASSES = 3                # re-select identity cases after merges, at most this often
INVESTIGATION_MAX_CONSECUTIVE_FAILURES = 3  # stop a queue run when the adapter keeps failing
INVESTIGATION_MAX_OUTPUT_TOKENS = 8_000   # per model turn
INVESTIGATION_MODEL = "claude-opus-5-5"
INVESTIGATION_EFFORT = "medium"
INVESTIGATION_PROMPT = "v1"            # which entry of harness.SYSTEM_PROMPTS; v2 is not yet validated

# Which tools each kind of case may call. Anything else is refused.
READ_TOOLS = {"get_record", "search_records", "get_claim_history",
              "compare_identifiers", "submit_evidence"}
TOOL_PERMISSIONS = {
    "identity": READ_TOOLS | {"propose_relationship"},
    "claim": READ_TOOLS | {"propose_claim_resolution"},
}

# How far a source type can be trusted as evidence ABOUT A RELATIONSHIP between
# two record sets (a merge is only as good as the document that justifies it).
RELATIONSHIP_EVIDENCE_AUTHORITY = {
    "registry": 0.9, "court_record": 0.8, "tax_transcript": 0.8, "bank_statement": 0.7,
    "application": 0.5, "correspondence": 0.5, "directory": 0.2,
}
RELATIONSHIP_EVIDENCE_MIN = 0.5        # a web listing alone can never justify a merge
CLAIM_EVIDENCE_MIN = 0.4               # ...nor decide a disputed value
MERGE_MIN_NAME_SIMILARITY = 0.75       # the two record sets must at least look like one name
EVIDENCE_QUOTE_MIN_CHARS = 12
EVIDENCE_QUOTE_MAX_CHARS = 500
CASE_MAX_NEIGHBOR_ENTITIES = 4         # other look-alike entities the agent may read for context

# List prices in USD per million tokens, used only to ESTIMATE cost from usage.
MODEL_PRICES_PER_MTOK = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
