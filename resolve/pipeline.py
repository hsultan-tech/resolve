"""Pipeline: the only module that WRITES to the database.

It wires the pure algorithms together in two modes:

  batch        ingest_batch -> resolve_all -> reconcile_entities
               (load everything, compute in memory, write results with COPY)

  incremental  ingest_incremental
               (one new record: find candidates through the blocking-key index,
                join / bridge / found an entity, re-reconcile only that entity)

Both modes use the same extract, score_pair and reconcile functions.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from itertools import groupby
from typing import Iterable, Optional

import psycopg

from . import config
from .blocking import blocking_keys, candidate_pairs
from .clustering import cluster
from .evidence import content_hash
from .extract import Mention, extract
from .matching import (MATCH, NON_MATCH, PairScore, build_holders, registration_conflict,
                       registration_labels, score_pair, shared_identifier_keys)
from .models import RecordIn
from .reconcile import ClaimView, Verdict, reconcile


VERIFIED_LINK_SCORE = 99.0     # a link accepted by the verifier outranks any computed score


class MergeRefused(Exception):
    """A merge would put two different tax ids into one entity."""


class DocumentConflict(Exception):
    """A document id that is already stored was sent again with different text.
    Documents are immutable: evidence spans point into the stored text. A
    revised document needs a new external_id."""

    def __init__(self, record_id: int, stored_hash: str, sent_hash: str):
        super().__init__(f"record {record_id} is already stored with different text")
        self.record_id, self.stored_hash, self.sent_hash = record_id, stored_hash, sent_hash


def _one_writer(conn: psycopg.Connection) -> None:
    """Wait for, and hold until this transaction ends, the single write lock."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (config.WRITE_LOCK_KEY,))


# ------------------------------------------------------------ helpers ------
def _reserve_ids(conn: psycopg.Connection, table: str, n: int) -> list[int]:
    """Take n ids from a table's sequence so rows can be bulk-loaded with COPY
    and still reference each other."""
    if n == 0:
        return []
    rows = conn.execute(
        "SELECT nextval(pg_get_serial_sequence(%s, 'id')) FROM generate_series(1, %s)",
        (table, n)).fetchall()
    return [r[0] for r in rows]


def _copy(conn: psycopg.Connection, table_and_columns: str, rows: Iterable[tuple]) -> None:
    with conn.cursor() as cur, cur.copy(f"COPY {table_and_columns} FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def _array_literal(ids: list[int]) -> str:
    return "{" + ",".join(str(i) for i in ids) + "}"


def _record_row(record_id: int, r: RecordIn, m: Mention) -> tuple:
    return (record_id, r.source_type, r.source_system, r.external_id, r.document_date,
            r.raw_text, content_hash(r.raw_text), m.name_raw, m.name_norm, m.tax_id,
            m.phone, m.address_norm, m.street_num, m.street, m.zip, m.state,
            m.registry_id, m.registered_year)


_RECORD_COLUMNS = ("source_records (id, source_type, source_system, external_id, "
                   "document_date, raw_text, content_hash, name_raw, name_norm, tax_id, "
                   "phone, address_norm, street_num, street, zip, state, "
                   "registry_id, registered_year)")
_CLAIM_COLUMNS = ("claims (record_id, attribute, period, value_norm, value_num, as_of, "
                  "span_start, span_end, quote)")
_RECON_COLUMNS = ("reconciliations (entity_id, attribute, period, status, "
                  "contradiction_type, resolved_value, rule, rationale, "
                  "supporting_claim_ids, conflicting_claim_ids, candidates)")


def _recon_row(entity_id: int, attribute: str, period: str, v: Verdict) -> tuple:
    candidates = json.dumps([{"value": c.value, "score": c.score, "claim_ids": c.claim_ids}
                             for c in v.candidates])
    return (entity_id, attribute, period, v.status.value, v.contradiction_type.value,
            v.resolved_value, v.rule, v.rationale, _array_literal(v.supporting_ids),
            _array_literal(v.conflicting_ids), candidates)


# -------------------------------------------------------- batch: ingest ----
def ingest_batch(conn: psycopg.Connection, records: list[RecordIn]) -> dict:
    """Extract and store many records. Documents already present (same
    source_system + external_id) are skipped."""
    seen = set(conn.execute("SELECT source_system, external_id FROM source_records").fetchall())
    fresh: list[RecordIn] = []
    for r in records:
        key = (r.source_system, r.external_id)
        if key not in seen:
            seen.add(key)
            fresh.append(r)

    ids = _reserve_ids(conn, "source_records", len(fresh))
    record_rows, key_rows, claim_rows = [], [], []
    for record_id, r in zip(ids, fresh):
        mention, claims = extract(r.source_type, r.raw_text)
        record_rows.append(_record_row(record_id, r, mention))
        key_rows.extend((key, record_id) for key in blocking_keys(mention))
        claim_rows.extend(
            (record_id, c.attribute, c.period, c.value_norm, c.value_num, r.document_date,
             c.span_start, c.span_end, c.quote) for c in claims)

    _copy(conn, _RECORD_COLUMNS, record_rows)
    _copy(conn, "blocking_keys (key, record_id)", key_rows)
    _copy(conn, _CLAIM_COLUMNS, claim_rows)
    conn.commit()
    return {"received": len(records), "inserted": len(fresh),
            "skipped_duplicates": len(records) - len(fresh), "claims": len(claim_rows)}


# ------------------------------------------------- batch: resolve all ------
def resolve_all(conn: psycopg.Connection) -> dict:
    """Rebuild every entity from scratch from the stored records."""
    _one_writer(conn)
    timings: dict[str, float] = {}
    t = time.perf_counter()
    rows = conn.execute(
        "SELECT id, source_type, name_raw, name_norm, tax_id, phone, street_num, street, zip, "
        "       registry_id, registered_year FROM source_records ORDER BY id").fetchall()
    mentions: dict[int, Mention] = {}
    source_type_of: dict[int, str] = {}
    for (rid, source_type, name_raw, name_norm, tax_id, phone, street_num, street, zip_code,
         registry_id, registered_year) in rows:
        mentions[rid] = Mention(name_raw=name_raw, name_norm=name_norm, tax_id=tax_id,
                                phone=phone, street_num=street_num, street=street, zip=zip_code,
                                registry_id=registry_id, registered_year=registered_year)
        source_type_of[rid] = source_type
    timings["load_s"] = time.perf_counter() - t

    t = time.perf_counter()
    pairs, block_stats = candidate_pairs(
        ((rid, blocking_keys(m)) for rid, m in mentions.items()), config.MAX_BLOCK_SIZE)
    timings["blocking_s"] = time.perf_counter() - t

    t = time.perf_counter()
    # A phone or premises used by records with two different tax ids belongs to
    # more than one legal entity; agreement on it is not evidence of identity.
    holders = build_holders([mentions[rid] for rid in sorted(mentions)], config.MAX_BLOCK_SIZE)
    scored = []
    for a, b in pairs:
        ps = score_pair(mentions[a], mentions[b], holders)
        if ps.decision != NON_MATCH:
            scored.append((a, b, ps))
    timings["scoring_s"] = time.perf_counter() - t

    # Links established by verified investigations are replayed as top-priority
    # edges, so a rebuild does not forget them. The tax-id rule still applies.
    verified = [(a, b) for a, b in conn.execute(
        "SELECT record_a, record_b FROM record_links WHERE relationship = 'same_entity'")
        if a in mentions and b in mentions]
    scored_pairs = {(a, b) for a, b, _ps in scored}
    for a, b in verified:
        if (a, b) not in scored_pairs:
            scored.append((a, b, PairScore(VERIFIED_LINK_SCORE, MATCH,
                                           {"verified_investigation": VERIFIED_LINK_SCORE},
                                           {"verified_investigation": "see record_links"})))
    verified_pairs = set(verified)

    t = time.perf_counter()
    assignment, refused = cluster(
        {rid: m.tax_id for rid, m in mentions.items()},
        [(a, b, VERIFIED_LINK_SCORE if (a, b) in verified_pairs else ps.score)
         for a, b, ps in scored if ps.decision == MATCH or (a, b) in verified_pairs],
        registration_of={rid: registration_labels(m) for rid, m in mentions.items()},
        verified=frozenset(verified_pairs))
    refused_pairs = set(refused)
    members: dict[int, list[int]] = defaultdict(list)
    for rid, root in assignment.items():
        members[root].append(rid)
    timings["clustering_s"] = time.perf_counter() - t

    t = time.perf_counter()
    conn.execute("TRUNCATE reconciliations, match_edges, entity_records, entities CASCADE")
    roots = sorted(members)
    entity_of_root = dict(zip(roots, _reserve_ids(conn, "entities", len(roots))))

    def canonical_name(record_ids: list[int]) -> Optional[str]:
        named = [r for r in record_ids if mentions[r].name_raw]
        if not named:
            return None
        # the name as written by the most authoritative source; lowest id breaks ties
        best = max(named, key=lambda r: (config.authority(source_type_of[r], "legal_name"), -r))
        return mentions[best].name_raw

    _copy(conn, "entities (id, canonical_name)",
          ((entity_of_root[root], canonical_name(members[root])) for root in roots))
    _copy(conn, "entity_records (record_id, entity_id)",
          ((rid, entity_of_root[root]) for rid, root in assignment.items()))
    _copy(conn, "match_edges (record_a, record_b, score, decision, features)",
          ((a, b, ps.score,
            "conflict" if (a, b) in refused_pairs
            else MATCH if (a, b) in verified_pairs else ps.decision,
            json.dumps({"weights": ps.features, "notes": ps.notes,
                        **({"verified_investigation": True} if (a, b) in verified_pairs else {})}))
           for a, b, ps in scored))
    conn.commit()
    timings["write_s"] = time.perf_counter() - t

    n = len(mentions)
    return {
        "records": n,
        "entities": len(roots),
        "exhaustive_pairs": n * (n - 1) // 2,
        **block_stats,
        "match_edges": sum(1 for a, b, ps in scored
                           if ps.decision == MATCH or (a, b) in verified_pairs) - len(refused),
        "possible_edges": sum(1 for a, b, ps in scored
                              if ps.decision != MATCH and (a, b) not in verified_pairs),
        "verified_links_replayed": len(verified),
        "refused_merges": len(refused),
        "timings": {k: round(v, 3) for k, v in timings.items()},
    }


# --------------------------------------------------- reconcile entities ----
_CLAIMS_FOR_RECONCILIATION = """
    SELECT er.entity_id, c.attribute, c.period, c.id, c.value_norm, c.value_num,
           c.as_of, s.source_type, s.source_system, c.quote
    FROM claims c
    JOIN entity_records er ON er.record_id = c.record_id
    JOIN source_records s  ON s.id = c.record_id
    {where}
    ORDER BY er.entity_id, c.attribute, c.period, c.id
"""


def reconcile_entities(conn: psycopg.Connection, entity_ids: Optional[list[int]] = None) -> dict:
    """Recompute reconciliations for the given entities (or all of them)."""
    t = time.perf_counter()
    if entity_ids is None:
        conn.execute("TRUNCATE reconciliations")
        query, params = _CLAIMS_FOR_RECONCILIATION.format(where=""), None
    else:
        conn.execute("DELETE FROM reconciliations WHERE entity_id = ANY(%s)", (entity_ids,))
        query = _CLAIMS_FOR_RECONCILIATION.format(where="WHERE er.entity_id = ANY(%s)")
        params = (entity_ids,)

    out_rows: list[tuple] = []
    by_status: dict[str, int] = defaultdict(int)
    with conn.cursor(name="claims_stream") as cur:      # server-side cursor: streams rows
        cur.itersize = 20_000
        cur.execute(query, params)
        for (entity_id, attribute, period), group in groupby(cur, key=lambda r: r[:3]):
            claims = [ClaimView(id=r[3], value_norm=r[4], value_num=r[5], as_of=r[6],
                                source_type=r[7], source_system=r[8], quote=r[9])
                      for r in group]
            verdict = reconcile(attribute, claims)
            by_status[verdict.status.value] += 1
            out_rows.append(_recon_row(entity_id, attribute, period, verdict))

    _copy(conn, _RECON_COLUMNS, out_rows)
    conn.commit()
    return {"reconciliations": len(out_rows), "by_status": dict(by_status),
            "seconds": round(time.perf_counter() - t, 3)}


def run_batch(conn: psycopg.Connection, records: list[RecordIn]) -> dict:
    """Full batch run: ingest, resolve, reconcile. Returns measured stats."""
    t0 = time.perf_counter()
    ingest = ingest_batch(conn, records)
    t1 = time.perf_counter()
    resolution = resolve_all(conn)
    t2 = time.perf_counter()
    reconciliation = reconcile_entities(conn)
    t3 = time.perf_counter()
    return {
        "ingest": {**ingest, "seconds": round(t1 - t0, 3)},
        "resolution": {**resolution, "seconds": round(t2 - t1, 3)},
        "reconciliation": reconciliation,
        "total_seconds": round(t3 - t0, 3),
    }


# -------------------------------------------------------- incremental ------
def _entity_tax_ids(conn: psycopg.Connection, entity_ids: list[int]) -> dict[int, set[str]]:
    result: dict[int, set[str]] = {e: set() for e in entity_ids}
    for entity_id, tax_id in conn.execute(
            "SELECT DISTINCT er.entity_id, s.tax_id FROM entity_records er "
            "JOIN source_records s ON s.id = er.record_id "
            "WHERE er.entity_id = ANY(%s) AND s.tax_id IS NOT NULL", (entity_ids,)):
        result[entity_id].add(tax_id)
    return result


def _entity_registrations(conn: psycopg.Connection, entity_ids: list[int]) -> dict[int, set[str]]:
    result: dict[int, set[str]] = {e: set() for e in entity_ids}
    for entity_id, registry_id, registered_year in conn.execute(
            "SELECT DISTINCT er.entity_id, s.registry_id, s.registered_year FROM entity_records er "
            "JOIN source_records s ON s.id = er.record_id WHERE er.entity_id = ANY(%s) "
            "AND (s.registry_id IS NOT NULL OR s.registered_year IS NOT NULL)", (entity_ids,)):
        result[entity_id] |= registration_labels(
            Mention(registry_id=registry_id, registered_year=registered_year))
    return result


def ingest_incremental(conn: psycopg.Connection, r: RecordIn) -> dict:
    """Add one record to an already-resolved database.

    Returns a dict describing what happened: which entity the record joined,
    whether that entity is new, and which entities were merged because the new
    record connected them.
    """
    _one_writer(conn)             # two identical requests at once: the second waits, then sees the first
    existing = conn.execute(
        "SELECT s.id, er.entity_id, s.content_hash FROM source_records s "
        "LEFT JOIN entity_records er ON er.record_id = s.id "
        "WHERE s.source_system = %s AND s.external_id = %s",
        (r.source_system, r.external_id)).fetchone()
    if existing:
        conn.commit()                                 # nothing was written: this releases the lock
        if existing[2] != content_hash(r.raw_text):
            raise DocumentConflict(existing[0], existing[2], content_hash(r.raw_text))
        return {"record_id": existing[0], "created": False, "entity_id": existing[1],
                "entity_created": False, "merged_entity_ids": [], "candidates_compared": 0}

    # 1. extract and store the record, its blocking keys and its claims
    mention, claims = extract(r.source_type, r.raw_text)
    record_id = _reserve_ids(conn, "source_records", 1)[0]
    _copy(conn, _RECORD_COLUMNS, [_record_row(record_id, r, mention)])
    keys = blocking_keys(mention)
    _copy(conn, "blocking_keys (key, record_id)", [(key, record_id) for key in keys])
    _copy(conn, _CLAIM_COLUMNS,
          [(record_id, c.attribute, c.period, c.value_norm, c.value_num, r.document_date,
            c.span_start, c.span_end, c.quote) for c in claims])

    # 2. candidates: records sharing a blocking key (index lookups, capped per key)
    key_hits = conn.execute(
        "SELECT k.key, b.record_id FROM unnest(%s::text[]) AS k(key) "
        "CROSS JOIN LATERAL (SELECT record_id FROM blocking_keys "
        "                    WHERE key = k.key AND record_id <> %s LIMIT %s) b",
        (keys, record_id, config.MAX_BLOCK_SIZE + 1)).fetchall()
    hits_per_key: dict[str, list[int]] = defaultdict(list)
    for key, candidate_id in key_hits:
        hits_per_key[key].append(candidate_id)
    candidate_ids = sorted({c for hits in hits_per_key.values()
                            if len(hits) < config.MAX_BLOCK_SIZE     # same cap as batch
                            for c in hits})

    # 3. score the new record against each candidate
    matches: list[tuple[float, int, int]] = []       # (score, candidate record, its entity)
    edge_rows = []
    if candidate_ids:
        # the new record's phone / premises: used by two different tax ids? (index lookup)
        # ...and the entities those share another phone / premises with (one step,
        # as in matching.build_holders). One family for all of this record's keys.
        own_keys = shared_identifier_keys(mention)
        family = {tax_id: name or "" for tax_id, name in conn.execute(
            "WITH direct AS (SELECT DISTINCT s.tax_id FROM blocking_keys k "
            "                JOIN source_records s ON s.id = k.record_id "
            "                WHERE k.key = ANY(%s) AND s.tax_id IS NOT NULL LIMIT %s), "
            "family_keys AS (SELECT DISTINCT k.key FROM blocking_keys k "
            "                JOIN source_records s ON s.id = k.record_id "
            "                WHERE s.tax_id IN (SELECT tax_id FROM direct) "
            "                  AND (k.key LIKE 'ph:%%' OR k.key LIKE 'az:%%') "
            "                UNION SELECT unnest(%s::text[])) "
            "SELECT s.tax_id, min(s.name_norm) FROM family_keys f "
            "JOIN blocking_keys k ON k.key = f.key "          # index lookups, never a scan
            "JOIN source_records s ON s.id = k.record_id "
            "WHERE s.tax_id IS NOT NULL GROUP BY s.tax_id ORDER BY s.tax_id LIMIT %s",
            (own_keys, config.MAX_BLOCK_SIZE, own_keys, config.MAX_BLOCK_SIZE))}
        holders = {key: family for key in own_keys} if len(family) > 1 else {}
        for (cid, name_raw, name_norm, tax_id, phone, street_num, street, zip_code, registry_id,
             registered_year, entity_id) in conn.execute(
                "SELECT s.id, s.name_raw, s.name_norm, s.tax_id, s.phone, s.street_num, s.street, "
                "       s.zip, s.registry_id, s.registered_year, er.entity_id "
                "FROM source_records s JOIN entity_records er ON er.record_id = s.id "
                "WHERE s.id = ANY(%s)", (candidate_ids,)):
            other = Mention(name_raw=name_raw, name_norm=name_norm, tax_id=tax_id, phone=phone,
                            street_num=street_num, street=street, zip=zip_code,
                            registry_id=registry_id, registered_year=registered_year)
            ps = score_pair(mention, other, holders)
            if ps.decision == NON_MATCH:
                continue
            edge_rows.append([cid, record_id, ps.score, ps.decision,
                              json.dumps({"weights": ps.features, "notes": ps.notes})])
            if ps.decision == MATCH:
                matches.append((ps.score, cid, entity_id))

    # 4. join the best-matching entity; bridge others if the tax-id rule allows
    matches.sort(key=lambda m: (-m[0], m[1]))
    tax_ids = _entity_tax_ids(conn, sorted({m[2] for m in matches}))
    registrations = _entity_registrations(conn, sorted({m[2] for m in matches}))
    target: Optional[int] = None
    target_tax_ids = {mention.tax_id} if mention.tax_id else set()
    target_registrations = registration_labels(mention)
    merged: list[int] = []
    refused_candidates: set[int] = set()
    for _score, cid, entity_id in matches:
        if entity_id == target or entity_id in merged:
            continue
        if (len(target_tax_ids | tax_ids[entity_id]) > 1
                or registration_conflict(target_registrations, registrations[entity_id])):
            refused_candidates.add(cid)              # two tax ids or two registrations: refuse
            continue
        target_tax_ids |= tax_ids[entity_id]
        target_registrations |= registrations[entity_id]
        if target is None:
            target = entity_id
        else:
            merged.append(entity_id)
    for row in edge_rows:
        if row[0] in refused_candidates:
            row[3] = "conflict"

    entity_created = target is None
    if entity_created:
        target = conn.execute("INSERT INTO entities (canonical_name) VALUES (%s) RETURNING id",
                              (mention.name_raw,)).fetchone()[0]
    if merged:
        conn.execute("UPDATE entity_records SET entity_id = %s WHERE entity_id = ANY(%s)",
                     (target, merged))
        conn.execute("DELETE FROM entities WHERE id = ANY(%s)", (merged,))  # cascades reconciliations
    conn.execute("INSERT INTO entity_records (record_id, entity_id) VALUES (%s, %s)",
                 (record_id, target))
    _copy(conn, "match_edges (record_a, record_b, score, decision, features)",
          [tuple(row) for row in edge_rows])

    # 5. only the touched entity needs new reconciliations
    reconcile_entities(conn, [target])               # commits
    return {"record_id": record_id, "created": True, "entity_id": target,
            "entity_created": entity_created, "merged_entity_ids": merged,
            "candidates_compared": len(candidate_ids)}


# ------------------------------------------- applying verified proposals ---
# These are the ONLY ways an investigation changes canonical data, and they
# are called only after investigate/verify.py has accepted a proposal.
def merge_entities(conn: psycopg.Connection, entity_a: int, entity_b: int) -> int:
    """Merge two entities; returns the surviving id. Re-checks the tax-id rule
    against the database, whatever the caller believes."""
    _one_writer(conn)
    tax_ids = _entity_tax_ids(conn, [entity_a, entity_b])
    if len(tax_ids[entity_a] | tax_ids[entity_b]) > 1:
        raise MergeRefused(f"entities {entity_a} and {entity_b} carry different tax ids")
    keep, absorb = min(entity_a, entity_b), max(entity_a, entity_b)
    conn.execute("UPDATE entity_records SET entity_id = %s WHERE entity_id = %s", (keep, absorb))
    conn.execute("DELETE FROM entities WHERE id = %s", (absorb,))     # cascades its reconciliations
    return keep


def apply_claim_resolution(conn: psycopg.Connection, reconciliation_id: int, value: str,
                           investigation_id: int, rationale: str) -> None:
    """Publish a candidate value chosen by a verified investigation. The value
    must be one of the stored candidates; its claims become the support."""
    _one_writer(conn)
    row = conn.execute(
        "SELECT status, candidates, supporting_claim_ids, conflicting_claim_ids "
        "FROM reconciliations WHERE id = %s FOR UPDATE", (reconciliation_id,)).fetchone()
    if row is None or row[0] != "UNRESOLVED":
        raise ValueError("reconciliation is missing or no longer unresolved")
    candidate = next((c for c in row[1] if c["value"] == value), None)
    if candidate is None:
        raise ValueError("value is not one of the stored candidates")
    every_claim = sorted(set(row[2]) | set(row[3]))
    supporting = sorted(candidate["claim_ids"])
    conn.execute(
        "UPDATE reconciliations SET status = 'RESOLVED', resolved_value = %s, "
        "rule = 'verified_investigation', rationale = %s, supporting_claim_ids = %s, "
        "conflicting_claim_ids = %s, investigation_id = %s, computed_at = now() WHERE id = %s",
        (value, f"Chosen by investigation {investigation_id} and accepted by the verifier: "
                f"{rationale}"[:2000],
         supporting, [c for c in every_claim if c not in supporting], investigation_id,
         reconciliation_id))
    conn.commit()
