"""Read side: build API responses from the database.

Evidence is re-verified here, on every read. The `verified` flag a client sees
was computed against the stored source text moments ago.
"""
from __future__ import annotations

from typing import Optional

import psycopg
from psycopg.rows import dict_row

from .evidence import verify_claim
from .models import (CandidateOut, EntityOut, EntitySummary, EvidenceChecks, EvidenceOut,
                     GraphEdge, GraphNode, GraphOut, MatchEdgeOut, ReconciliationOut, RecordOut,
                     RecordSummary, StatsOut)

_RECON_COLUMNS = ("id, entity_id, attribute, period, status, contradiction_type, "
                  "resolved_value, rule, rationale, supporting_claim_ids, "
                  "conflicting_claim_ids, candidates")


def _evidence_for(conn: psycopg.Connection, claim_ids: list[int]) -> dict[int, EvidenceOut]:
    if not claim_ids:
        return {}
    out: dict[int, EvidenceOut] = {}
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "SELECT c.id, c.record_id, c.attribute, c.value_norm, c.span_start, c.span_end, "
            "       c.quote, s.source_type, s.source_system, s.document_date, s.raw_text, "
            "       s.content_hash "
            "FROM claims c JOIN source_records s ON s.id = c.record_id "
            "WHERE c.id = ANY(%s)", (claim_ids,))
        for row in cur:
            check = verify_claim(row["raw_text"], row["content_hash"], row["attribute"],
                                 row["value_norm"], row["span_start"], row["span_end"],
                                 row["quote"])
            out[row["id"]] = EvidenceOut(
                claim_id=row["id"], record_id=row["record_id"],
                source_type=row["source_type"], source_system=row["source_system"],
                document_date=row["document_date"], value=row["value_norm"],
                quote=row["quote"], span_start=row["span_start"], span_end=row["span_end"],
                verified=check.verified,
                checks=EvidenceChecks(span=check.span_ok, value=check.value_ok,
                                      hash=check.hash_ok))
    return out


def _build_reconciliations(conn: psycopg.Connection, rows: list[dict]) -> list[ReconciliationOut]:
    claim_ids = sorted({cid for row in rows
                        for cid in row["supporting_claim_ids"] + row["conflicting_claim_ids"]})
    evidence = _evidence_for(conn, claim_ids)
    return [
        ReconciliationOut(
            id=row["id"], entity_id=row["entity_id"], attribute=row["attribute"],
            period=row["period"], status=row["status"],
            contradiction_type=row["contradiction_type"],
            resolved_value=row["resolved_value"], rule=row["rule"],
            rationale=row["rationale"],
            candidates=[CandidateOut(**c) for c in row["candidates"]],
            supporting=[evidence[c] for c in row["supporting_claim_ids"]],
            conflicting=[evidence[c] for c in row["conflicting_claim_ids"]])
        for row in rows
    ]


def entity_reconciliations(conn: psycopg.Connection, entity_id: int) -> list[ReconciliationOut]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"SELECT {_RECON_COLUMNS} FROM reconciliations WHERE entity_id = %s "
            "ORDER BY attribute, period", (entity_id,)).fetchall()
    return _build_reconciliations(conn, rows)


def list_reconciliations(conn: psycopg.Connection, status: Optional[str],
                         contradiction_type: Optional[str], limit: int,
                         offset: int) -> list[ReconciliationOut]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            f"SELECT {_RECON_COLUMNS} FROM reconciliations "
            "WHERE (%(status)s::text IS NULL OR status = %(status)s) "
            "  AND (%(ctype)s::text IS NULL OR contradiction_type = %(ctype)s) "
            "ORDER BY id LIMIT %(limit)s OFFSET %(offset)s",
            {"status": status, "ctype": contradiction_type, "limit": limit,
             "offset": offset}).fetchall()
    return _build_reconciliations(conn, rows)


def get_entity(conn: psycopg.Connection, entity_id: int) -> Optional[EntityOut]:
    with conn.cursor(row_factory=dict_row) as cur:
        entity = cur.execute("SELECT id, canonical_name FROM entities WHERE id = %s",
                             (entity_id,)).fetchone()
        if entity is None:
            return None
        records = cur.execute(
            "SELECT s.id, s.source_type, s.source_system, s.external_id, s.document_date, "
            "       s.name_raw "
            "FROM entity_records er JOIN source_records s ON s.id = er.record_id "
            "WHERE er.entity_id = %s ORDER BY s.document_date, s.id", (entity_id,)).fetchall()
        record_ids = [r["id"] for r in records]
        edges = cur.execute(
            "SELECT record_a, record_b, score, decision, features FROM match_edges "
            "WHERE record_a = ANY(%(ids)s) OR record_b = ANY(%(ids)s) "
            "ORDER BY score DESC, record_a, record_b", {"ids": record_ids}).fetchall()
    return EntityOut(id=entity["id"], canonical_name=entity["canonical_name"],
                     records=[RecordSummary(**r) for r in records],
                     match_edges=[MatchEdgeOut(**e) for e in edges])


def search_entities(conn: psycopg.Connection, q: Optional[str], limit: int,
                    offset: int) -> list[EntitySummary]:
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT e.id, e.canonical_name, "
            "  (SELECT count(*) FROM entity_records er WHERE er.entity_id = e.id) AS record_count, "
            "  (SELECT count(*) FROM reconciliations r "
            "   WHERE r.entity_id = e.id AND r.status = 'UNRESOLVED') AS unresolved_count "
            "FROM entities e "
            "WHERE (%(q)s::text IS NULL OR e.canonical_name ILIKE '%%' || %(q)s || '%%') "
            "ORDER BY e.id LIMIT %(limit)s OFFSET %(offset)s",
            {"q": q, "limit": limit, "offset": offset}).fetchall()
    return [EntitySummary(**r) for r in rows]


def get_record(conn: psycopg.Connection, record_id: int) -> Optional[RecordOut]:
    with conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT s.id, s.source_type, s.source_system, s.external_id, s.document_date, "
            "       s.name_raw, s.raw_text, s.content_hash, er.entity_id "
            "FROM source_records s LEFT JOIN entity_records er ON er.record_id = s.id "
            "WHERE s.id = %s", (record_id,)).fetchone()
    return RecordOut(**row) if row else None


def stats(conn: psycopg.Connection) -> StatsOut:
    count = lambda table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    grouped = lambda table, column: dict(conn.execute(
        f"SELECT {column}, count(*) FROM {table} GROUP BY {column} ORDER BY {column}").fetchall())
    return StatsOut(
        records=count("source_records"), entities=count("entities"), claims=count("claims"),
        match_edges=grouped("match_edges", "decision"),
        reconciliations_by_status=grouped("reconciliations", "status"),
        reconciliations_by_contradiction=grouped("reconciliations", "contradiction_type"))


def entity_graph(conn: psycopg.Connection, entity_id: int) -> Optional[GraphOut]:
    """The entity as a graph a UI can draw. Built from stored rows only."""
    entity = get_entity(conn, entity_id)
    if entity is None:
        return None
    nodes: dict[str, GraphNode] = {}
    edges: list[GraphEdge] = []
    own = {r.id for r in entity.records}
    for r in entity.records:
        nodes[f"record:{r.id}"] = GraphNode(
            id=f"record:{r.id}", type="record", label=f"{r.source_type} {r.document_date}",
            data=r.model_dump(mode="json"))

    # record <-> record: the stored pair scores, including links to OTHER entities
    outside = sorted({x for e in entity.match_edges for x in (e.record_a, e.record_b)} - own)
    entity_of = dict(conn.execute(
        "SELECT er.record_id, er.entity_id FROM entity_records er WHERE er.record_id = ANY(%s)",
        (outside,)).fetchall())
    names = dict(conn.execute("SELECT id, canonical_name FROM entities WHERE id = ANY(%s)",
                              (sorted(set(entity_of.values())),)).fetchall())

    def node_for(record_id: int) -> str:
        if record_id in own:
            return f"record:{record_id}"
        other = entity_of[record_id]
        nodes.setdefault(f"entity:{other}", GraphNode(
            id=f"entity:{other}", type="entity", label=names.get(other) or f"entity {other}",
            data={"entity_id": other}))
        return f"entity:{other}"

    for e in entity.match_edges:
        edges.append(GraphEdge(source=node_for(e.record_a), target=node_for(e.record_b),
                               type=e.decision,
                               data={"record_a": e.record_a, "record_b": e.record_b,
                                     "score": e.score, **e.features}))

    # record -> value: one edge per claim, labelled with its role in the verdict
    for recon in entity_reconciliations(conn, entity_id):
        value_id = f"value:{recon.id}"
        nodes[value_id] = GraphNode(
            id=value_id, type="value",
            label=f"{recon.attribute} {recon.period}".strip(),
            data={"reconciliation_id": recon.id, "status": recon.status,
                  "contradiction_type": recon.contradiction_type,
                  "resolved_value": recon.resolved_value, "rule": recon.rule})
        for role, evidence in (("supporting", recon.supporting), ("conflicting", recon.conflicting)):
            for ev in evidence:
                edges.append(GraphEdge(
                    source=f"record:{ev.record_id}", target=value_id, type="asserts",
                    data={"role": role, "claim_id": ev.claim_id, "value": ev.value,
                          "quote": ev.quote, "span_start": ev.span_start,
                          "span_end": ev.span_end, "verified": ev.verified}))

    # relationships established by verified investigations
    for a, b, relationship, basis, investigation_id in conn.execute(
            "SELECT record_a, record_b, relationship, basis, investigation_id FROM record_links "
            "WHERE record_a = ANY(%(ids)s) OR record_b = ANY(%(ids)s)", {"ids": sorted(own)}):
        missing = [x for x in (a, b) if x not in own and x not in entity_of]
        if missing:
            entity_of.update(conn.execute(
                "SELECT record_id, entity_id FROM entity_records WHERE record_id = ANY(%s)",
                (missing,)).fetchall())
        edges.append(GraphEdge(source=node_for(a), target=node_for(b), type="verified_link",
                               data={"relationship": relationship, "basis": basis,
                                     "investigation_id": investigation_id,
                                     "record_a": a, "record_b": b}))
    return GraphOut(entity_id=entity_id, nodes=list(nodes.values()), edges=edges)
