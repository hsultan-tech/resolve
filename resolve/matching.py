"""Pair scoring: how strongly do two records look like the same business?

An additive score in the spirit of Fellegi-Sunter record linkage. Each field
votes: positive weight if it agrees, negative if it disagrees, and ZERO if
either record lacks the field (missing data is not evidence either way).

The per-field votes are returned alongside the total, so every match decision
can be explained: "+12 same tax id, +3 name differs by a typo, -2 different zip".
"""
from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from . import config
from .extract import Mention

MATCH, POSSIBLE, NON_MATCH = "match", "possible", "non_match"


@dataclass(slots=True)
class PairScore:
    score: float
    decision: str                 # match | possible | non_match
    features: dict[str, float]    # field -> weight it contributed
    notes: dict[str, str]         # field -> why, in a word


def is_near_miss(a: str, b: str) -> bool:
    """True if two equal-length id strings differ by one digit or one adjacent swap."""
    if len(a) != len(b) or a == b:
        return False
    diff = [i for i in range(len(a)) if a[i] != b[i]]
    if len(diff) == 1:
        return True
    return (len(diff) == 2 and diff[1] == diff[0] + 1
            and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])


def name_similarity(a: str, b: str) -> float:
    """0..1, insensitive to word order ('smith plumbing' == 'plumbing smith')."""
    return fuzz.token_sort_ratio(a, b) / 100.0


def score_pair(a: Mention, b: Mention) -> PairScore:
    features: dict[str, float] = {}
    notes: dict[str, str] = {}
    tax_id_near_miss = False

    if a.tax_id and b.tax_id:
        if a.tax_id == b.tax_id:
            features["tax_id"], notes["tax_id"] = config.W_TAX_ID_EQUAL, "equal"
        elif is_near_miss(a.tax_id, b.tax_id):
            features["tax_id"], notes["tax_id"] = config.W_TAX_ID_NEAR, "near_miss"
            tax_id_near_miss = True
        else:
            features["tax_id"], notes["tax_id"] = config.W_TAX_ID_DIFFERENT, "different"

    if a.name_norm and b.name_norm:
        similarity = name_similarity(a.name_norm, b.name_norm)
        for floor, weight in config.NAME_LEVELS:
            if similarity >= floor:
                features["name"], notes["name"] = weight, f"similarity={similarity:.2f}"
                break

    if a.phone and b.phone:
        if a.phone == b.phone:
            features["phone"], notes["phone"] = config.W_PHONE_EQUAL, "equal"
        else:
            features["phone"], notes["phone"] = config.W_PHONE_DIFFERENT, "different"

    if a.zip and b.zip and a.street_num and b.street_num:
        if a.zip != b.zip:
            features["address"], notes["address"] = config.W_ADDRESS_DIFFERENT, "different_zip"
        elif (a.street_num == b.street_num
              and fuzz.ratio(a.street or "", b.street or "") / 100.0
              >= config.ADDRESS_STREET_SIMILARITY):
            features["address"], notes["address"] = config.W_ADDRESS_EQUAL, "equal"
        else:
            features["address"], notes["address"] = config.W_ADDRESS_SAME_ZIP, "same_zip_only"

    score = sum(features.values())
    if score >= config.MATCH_THRESHOLD:
        decision = MATCH
    elif score >= config.POSSIBLE_THRESHOLD:
        decision = POSSIBLE
    else:
        decision = NON_MATCH
    # Two different-but-almost-equal tax ids: likely a typo, but we will not
    # merge on a guess. Keep the pair visible for review instead.
    if tax_id_near_miss and decision == MATCH:
        decision = POSSIBLE
    return PairScore(score, decision, features, notes)
