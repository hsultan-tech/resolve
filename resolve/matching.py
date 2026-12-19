"""Pair scoring: how strongly do two records look like the same business?

An additive score in the spirit of Fellegi-Sunter record linkage. Each field
votes: positive weight if it agrees, negative if it disagrees, and ZERO if
either record lacks the field (missing data is not evidence either way).

The per-field votes are returned alongside the total, so every match decision
can be explained: "+12 same tax id, +3 name differs by a typo, -2 different zip".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from rapidfuzz import fuzz

from . import config
from .blocking import distinctive_tokens
from .extract import Mention
from .normalize import legal_form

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


def registration_labels(m: Mention) -> set[str]:
    """What a registry says identifies this legal entity. A cluster built by
    the rules may hold at most one value of each kind."""
    labels = set()
    if m.registry_id:
        labels.add(f"file_number:{m.registry_id}")
    if m.registered_year:
        labels.add(f"formation_year:{m.registered_year}")
    return labels


def registration_conflict(a: set[str], b: set[str]) -> Optional[str]:
    """The kind of registration two label sets disagree on, or None."""
    kinds: dict[str, set[str]] = {}
    for label in sorted(a | b):
        kinds.setdefault(label.split(":")[0], set()).add(label)
    return next((kind for kind, values in sorted(kinds.items()) if len(values) > 1), None)


def shared_identifier_keys(m: Mention) -> list[str]:
    """The keys under which a record's phone and premises are looked up when
    asking 'does this identifier belong to more than one legal entity?'."""
    keys = []
    if m.phone:
        keys.append(f"ph:{m.phone}")
    if m.street_num and m.zip:
        keys.append(f"az:{m.street_num}|{m.zip}")
    return keys


Holders = dict[str, dict[str, str]]     # identifier key -> {tax id: name of a record using it}


def build_holders(mentions: list[Mention], max_block_size: int) -> Holders:
    """For every phone / premises key: the legal entities (tax ids) that use it,
    together with the entities those share any other phone or premises with.

    Two companies of one family at one address make BOTH of their phones
    ambiguous for a record that names neither tax id - so the family is
    followed one step. Keys used by too many tax ids (a registered agent's
    office) are skipped like any oversized block.
    """
    users: dict[str, dict[str, str]] = {}
    keys_of: dict[str, set[str]] = {}
    for m in mentions:
        if m.tax_id:
            for key in shared_identifier_keys(m):
                users.setdefault(key, {}).setdefault(m.tax_id, m.name_norm or "")
                keys_of.setdefault(m.tax_id, set()).add(key)
    users = {key: by_tax_id for key, by_tax_id in users.items() if len(by_tax_id) <= max_block_size}
    holders: Holders = {}
    for key, by_tax_id in users.items():
        family = dict(by_tax_id)
        for tax_id in by_tax_id:
            for other_key in sorted(keys_of[tax_id]):
                for other_tax_id, name in users.get(other_key, {}).items():
                    family.setdefault(other_tax_id, name)
        if len(family) > 1:
            holders[key] = family
    return holders


def is_contested(key: str, a: Mention, b: Mention, holders: Holders) -> bool:
    """Is this phone / premises used under two different tax ids by businesses
    whose names fit the pair being compared? Then it cannot tell them apart."""
    by_tax_id = holders.get(key, {})
    names = [n for n in (a.name_norm, b.name_norm) if n]
    fitting = [tax_id for tax_id, holder_name in sorted(by_tax_id.items())
               if not names or not holder_name
               or any(name_similarity(holder_name, n) >= config.MATCH_MIN_NAME_SIMILARITY
                      for n in names)]
    if len(fitting) < 2:
        return False                     # at most one entity this name could mean
    # Several entities with a fitting name use this identifier. It still tells
    # them apart when the name does: both records carry the same name, exactly
    # one of those entities carries it too, and it is not just a short form of
    # another one's name ('Calloway Mechanical' fits 'Calloway Mechanical
    # Services Inc' as well as 'Calloway Mechanical LLC').
    if len(names) == 2 and name_similarity(names[0], names[1]) >= config.NAME_SAME:
        def same(tax_id: str) -> bool:
            return bool(by_tax_id[tax_id]) and all(
                name_similarity(by_tax_id[tax_id], n) >= config.NAME_SAME for n in names)
        named_so = [tax_id for tax_id in fitting if same(tax_id)]
        short_form = any(set(names[0].split()) <= set(by_tax_id[tax_id].split())
                         for tax_id in fitting if not same(tax_id))
        return len(named_so) != 1 or short_form
    return True


def score_pair(a: Mention, b: Mention, holders: Holders | None = None) -> PairScore:
    """`holders`: for each phone / premises key, the tax ids (with a name) of the
    records that use it. Agreement on a contested identifier proves nothing."""
    holders = holders or {}
    features: dict[str, float] = {}
    notes: dict[str, str] = {}
    tax_id_near_miss = False
    name_similar_enough = False
    names_related = False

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
        name_similar_enough = similarity >= config.MATCH_MIN_NAME_SIMILARITY
        shorter, longer = sorted((set(distinctive_tokens(a.name_norm)),
                                  set(distinctive_tokens(b.name_norm))), key=len)
        names_related = (similarity >= config.RELATED_NAME_SIMILARITY
                         or (bool(shorter) and shorter <= longer))      # one name inside the other
        for floor, weight in config.NAME_LEVELS:
            if similarity >= floor:
                features["name"], notes["name"] = weight, f"similarity={similarity:.2f}"
                break

    if a.phone and b.phone:
        if a.phone == b.phone and is_contested(f"ph:{a.phone}", a, b, holders):
            features["phone"], notes["phone"] = (config.W_SHARED_IDENTIFIER,
                                                 "equal_but_used_by_two_tax_ids")
        elif a.phone == b.phone:
            features["phone"], notes["phone"] = config.W_PHONE_EQUAL, "equal"
        else:
            features["phone"], notes["phone"] = config.W_PHONE_DIFFERENT, "different"

    if a.zip and b.zip and a.street_num and b.street_num:
        if a.zip != b.zip:
            features["address"], notes["address"] = config.W_ADDRESS_DIFFERENT, "different_zip"
        elif (a.street_num == b.street_num
              and fuzz.ratio(a.street or "", b.street or "") / 100.0
              >= config.ADDRESS_STREET_SIMILARITY):
            if is_contested(f"az:{a.street_num}|{a.zip}", a, b, holders):
                features["address"], notes["address"] = (config.W_SHARED_IDENTIFIER,
                                                         "equal_but_used_by_two_tax_ids")
            else:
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
    # Related names and nothing against: not a match, but worth investigating.
    if decision == NON_MATCH and names_related and score >= 0 and notes.get("tax_id") != "different":
        decision, notes["candidate"] = POSSIBLE, "related_names_only"
    # Guards: what agreement may not do by itself (see config). Each demotes an
    # automatic merge to a pair that is queued for investigation.
    if decision == MATCH and notes.get("tax_id") != "equal":
        forms = legal_form(a.name_raw), legal_form(b.name_raw)
        registration = registration_conflict(registration_labels(a), registration_labels(b))
        if registration:
            decision, notes["guard"] = POSSIBLE, f"registration_conflict:{registration}"
        elif not name_similar_enough:
            decision, notes["guard"] = POSSIBLE, "no_tax_id_and_no_comparable_name"
        elif forms[0] and forms[1] and forms[0] != forms[1]:
            decision, notes["guard"] = POSSIBLE, f"legal_form_conflict:{forms[0]}/{forms[1]}"
    return PairScore(score, decision, features, notes)
