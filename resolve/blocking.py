"""Blocking: decide which record pairs are worth comparing at all.

Comparing every pair of N records costs N*(N-1)/2 comparisons. Instead each
record emits a few short 'blocking keys'; two records become a candidate pair
only if they share at least one key. The keys are chosen so that two records
of the same business almost always share one.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from . import config
from .extract import Mention

NAME_PREFIX_LENGTH = 5


def blocking_keys(m: Mention) -> list[str]:
    keys: list[str] = []
    if m.tax_id:
        keys.append(f"ein:{m.tax_id}")                       # same tax id
    if m.phone:
        keys.append(f"ph:{m.phone}")                         # same phone
    if m.name_norm and m.zip:
        compact = m.name_norm.replace(" ", "")
        keys.append(f"nz:{compact[:NAME_PREFIX_LENGTH]}|{m.zip}")   # similar name, same area
    if m.street_num and m.zip:
        keys.append(f"az:{m.street_num}|{m.zip}")            # same premises
    if m.name_norm:
        keys.append("nm:" + " ".join(sorted(m.name_norm.split())))  # same name anywhere
        for token in sorted(set(distinctive_tokens(m.name_norm))):
            keys.append(f"tk:{token}")                       # a distinctive word of the name
    return keys


def distinctive_tokens(name_norm: str) -> list[str]:
    """The words of a name that identify a business rather than describe its trade."""
    return [t for t in name_norm.split()
            if len(t) >= config.NAME_TOKEN_MIN_LENGTH and not t.isdigit()
            and t not in config.GENERIC_NAME_WORDS]


def candidate_pairs(
    keys_by_record: Iterable[tuple[int, list[str]]], max_block_size: int
) -> tuple[set[tuple[int, int]], dict[str, int]]:
    """Return every unordered pair (a < b) of records that share a usable key.

    A key shared by more than max_block_size records is skipped: it is too
    common to discriminate and would cost block_size^2 comparisons.
    """
    blocks: dict[str, list[int]] = defaultdict(list)
    for record_id, keys in keys_by_record:
        for key in keys:
            blocks[key].append(record_id)

    pairs: set[tuple[int, int]] = set()
    skipped_blocks = 0
    largest_block = 0
    for members in blocks.values():
        size = len(members)
        largest_block = max(largest_block, size)
        if size < 2:
            continue
        if size > max_block_size:
            skipped_blocks += 1
            continue
        members.sort()
        for i in range(size):
            a = members[i]
            for j in range(i + 1, size):
                pairs.add((a, members[j]))

    stats = {
        "blocks": len(blocks),
        "skipped_oversized_blocks": skipped_blocks,
        "largest_block": largest_block,
        "candidate_pairs": len(pairs),
    }
    return pairs, stats
