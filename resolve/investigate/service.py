"""Database side of investigations: choose cases, run them, record the trace,
and apply what the verifier accepts.

Order of authority:  agent proposes  ->  verify.py decides  ->  pipeline.py applies.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from typing import Callable, Optional

from .. import config, pipeline
from ..extract import Mention
from .adapters.anthropic_adapter import estimate_cost_usd
from .context import CaseContext, ClaimView, EdgeView, ReconciliationView, RecordView
from .harness import run_investigation
from .types import Case, Limits, ModelAdapter, Outcome, Usage, Validation
from .verify import verify


# ------------------------------------------------------- case selection ----
def select_identity_cases(conn, limit: int = 50) -> tuple[list[Case], dict]:
    """Entity pairs worth an investigation, strongest 'possible' link first.

    Being selective is the point: most undecided pairs are never sent to a model.
      - a pair carrying two different tax ids can never be merged -> skipped
      - a pair already ruled on (distinct / successor link) -> skipped
      - a pair already investigated with the same evidence in scope -> skipped
    """
    rows = conn.execute("""
        WITH pairs AS (
            SELECT least(ea.entity_id, eb.entity_id) AS a, greatest(ea.entity_id, eb.entity_id) AS b,
                   max(m.score) AS score, count(*) AS edges
            FROM match_edges m
            JOIN entity_records ea ON ea.record_id = m.record_a
            JOIN entity_records eb ON eb.record_id = m.record_b
            WHERE m.decision = 'possible' AND ea.entity_id <> eb.entity_id
            GROUP BY 1, 2)
        SELECT p.a, p.b, p.score,
               (SELECT count(DISTINCT s.tax_id) FROM entity_records er
                JOIN source_records s ON s.id = er.record_id
                WHERE er.entity_id IN (p.a, p.b) AND s.tax_id IS NOT NULL) AS tax_ids,
               EXISTS (SELECT 1 FROM record_links l
                       JOIN entity_records la ON la.record_id = l.record_a
                       JOIN entity_records lb ON lb.record_id = l.record_b
                       WHERE (la.entity_id, lb.entity_id) IN ((p.a, p.b), (p.b, p.a))) AS ruled
        FROM pairs p ORDER BY p.score DESC, p.a, p.b""").fetchall()

    funnel = {"undecided_pairs": len(rows), "skipped_two_tax_ids": 0, "skipped_already_ruled": 0,
              "skipped_already_investigated": 0, "selected": 0, "over_limit": 0}
    cases: list[Case] = []
    for a, b, _score, tax_ids, ruled in rows:
        if tax_ids > 1:
            funnel["skipped_two_tax_ids"] += 1
        elif ruled:
            funnel["skipped_already_ruled"] += 1
        elif len(cases) >= limit:
            funnel["over_limit"] += 1                    # left for a later run
        elif _already_investigated(conn, Case("identity", a, b)):
            funnel["skipped_already_investigated"] += 1
        else:
            cases.append(Case("identity", a, b))
    funnel["selected"] = len(cases)
    return cases, funnel


def select_claim_cases(conn, limit: int = 50) -> tuple[list[Case], dict]:
    """UNRESOLVED value conflicts (not suspected entity mismatches) not yet investigated."""
    rows = conn.execute(
        "SELECT id, entity_id FROM reconciliations "
        "WHERE status = 'UNRESOLVED' AND contradiction_type = 'SOURCE_CONFLICT' "
        "ORDER BY id").fetchall()
    funnel = {"unresolved_conflicts": len(rows), "skipped_already_investigated": 0,
              "selected": 0, "over_limit": 0}
    cases: list[Case] = []
    for reconciliation_id, entity_id in rows:
        case = Case("claim", entity_id, reconciliation_id=reconciliation_id)
        if len(cases) >= limit:
            funnel["over_limit"] += 1
        elif _already_investigated(conn, case):
            funnel["skipped_already_investigated"] += 1
        else:
            cases.append(case)
    funnel["selected"] = len(cases)
    return cases, funnel


def cases_for_entity(conn, entity_id: int) -> list[Case]:
    """The undecided questions that involve one entity (used after an incremental update)."""
    identity, _ = select_identity_cases(conn, limit=10_000)
    claims, _ = select_claim_cases(conn, limit=10_000)
    return ([c for c in identity if entity_id in (c.entity_a, c.entity_b)]
            + [c for c in claims if c.entity_a == entity_id])


def validate_case(conn, case: Case) -> Optional[str]:
    """Why this case cannot be investigated, or None if it can."""
    if case.kind == "identity":
        if case.entity_a is None or case.entity_b is None or case.entity_a == case.entity_b:
            return "an identity case needs two different entities"
        if not _entities_exist(conn, case):
            return "entity not found"
        return None
    row = conn.execute("SELECT entity_id, status FROM reconciliations WHERE id = %s",
                       (case.reconciliation_id,)).fetchone()
    if row is None:
        return "reconciliation not found"
    if row[1] != "UNRESOLVED":
        return "only UNRESOLVED reconciliations can be investigated"
    return None


# ---------------------------------------------------------- the snapshot ---
def _subject_key_and_fingerprint(conn, case: Case) -> tuple[str, str]:
    """A key that survives entity renumbering (built from record ids) and a
    fingerprint of the evidence in scope (changes when a record is added)."""
    entities = [e for e in (case.entity_a, case.entity_b) if e is not None]
    rows = conn.execute(
        "SELECT entity_id, array_agg(record_id ORDER BY record_id) FROM entity_records "
        "WHERE entity_id = ANY(%s) GROUP BY entity_id", (entities,)).fetchall()
    by_entity = dict(rows)
    anchors = sorted(str(min(by_entity.get(e) or [0])) for e in entities)
    if case.kind == "identity":
        key = "identity:" + ":".join(anchors)
    else:
        attribute, period = conn.execute(
            "SELECT attribute, period FROM reconciliations WHERE id = %s",
            (case.reconciliation_id,)).fetchone()
        key = f"claim:{anchors[0]}:{attribute}:{period}"
    all_records = sorted(r for ids in by_entity.values() for r in ids)
    return key, hashlib.sha1(json.dumps(all_records).encode()).hexdigest()[:16]


def _already_investigated(conn, case: Case) -> bool:
    key, fingerprint = _subject_key_and_fingerprint(conn, case)
    return conn.execute(
        "SELECT 1 FROM investigations WHERE subject_key = %s AND fingerprint = %s "
        "AND status = 'completed' AND outcome IN ('rejected', 'abstained') LIMIT 1",
        (key, fingerprint)).fetchone() is not None


def build_context(conn, case: Case) -> CaseContext:
    subjects = tuple(e for e in (case.entity_a, case.entity_b) if e is not None)
    neighbors: tuple[int, ...] = ()
    if case.kind == "identity":
        # other entities with a 'possible' link to either subject: readable for context
        rows = conn.execute("""
            SELECT DISTINCT other.entity_id
            FROM match_edges m
            JOIN entity_records mine  ON mine.record_id  IN (m.record_a, m.record_b)
            JOIN entity_records other ON other.record_id IN (m.record_a, m.record_b)
            WHERE m.decision IN ('possible', 'conflict') AND mine.entity_id = ANY(%s)
              AND other.entity_id <> ALL(%s)
            ORDER BY 1 LIMIT %s""", (list(subjects), list(subjects),
                                     config.CASE_MAX_NEIGHBOR_ENTITIES)).fetchall()
        neighbors = tuple(r[0] for r in rows)
    scope = list(subjects + neighbors)

    records = {}
    for row in conn.execute(
            "SELECT s.id, er.entity_id, s.source_type, s.source_system, s.document_date, "
            "       s.raw_text, s.name_raw, s.name_norm, s.tax_id, s.phone, s.address_norm, "
            "       s.street_num, s.street, s.zip, s.state "
            "FROM entity_records er JOIN source_records s ON s.id = er.record_id "
            "WHERE er.entity_id = ANY(%s)", (scope,)):
        records[row[0]] = RecordView(row[0], row[1], row[2], row[3], row[4], row[5],
                                     Mention(*row[6:]))
    record_ids = list(records)
    claims = [ClaimView(c[0], c[1], records[c[1]].entity_id, *c[2:]) for c in conn.execute(
        "SELECT id, record_id, attribute, period, value_norm, as_of, span_start, span_end, quote "
        "FROM claims WHERE record_id = ANY(%s)", (record_ids,))]
    edges = [EdgeView(*e) for e in conn.execute(
        "SELECT record_a, record_b, score, decision, features FROM match_edges "
        "WHERE record_a = ANY(%(ids)s) AND record_b = ANY(%(ids)s)", {"ids": record_ids})]
    reconciliations = [ReconciliationView(*r) for r in conn.execute(
        "SELECT id, entity_id, attribute, period, status, contradiction_type, rationale, candidates "
        "FROM reconciliations WHERE entity_id = ANY(%s)", (scope,))]
    return CaseContext(case, records, claims, edges, reconciliations, subjects, neighbors)


# ----------------------------------------------------------- run + apply ---
def investigate(conn, case: Case, adapter: ModelAdapter, limits: Optional[Limits] = None,
                investigation_id: Optional[int] = None) -> dict:
    """Run one investigation end to end. Returns the stored investigation row.

    Events are committed as they happen, so a client polling the events
    endpoint sees the run progress.
    """
    if investigation_id is None:
        investigation_id = open_investigation(conn, case, adapter)
    ctx = build_context(conn, case)

    def store_event(event: dict) -> None:
        conn.execute(
            "INSERT INTO investigation_events (investigation_id, seq, type, payload) "
            "VALUES (%s, %s, %s, %s)",
            (investigation_id, event["seq"], event["type"], json.dumps(event["payload"], default=str)))
        conn.commit()

    try:
        outcome = run_investigation(ctx, adapter, limits, on_event=store_event)
    except Exception as error:                       # adapter unavailable, bug in a request...
        _record_failure(conn, investigation_id, error)
        raise

    validation: Optional[Validation] = None
    result, applied = "abstained", None
    if outcome.proposal is not None:
        validation = verify(ctx, outcome.proposal, outcome.evidence)
        if validation.accepted:
            applied = _apply(conn, ctx, outcome, validation, investigation_id)
            result = "applied"
        elif outcome.proposal.decision in ("undetermined", "abstain"):
            result = "abstained"
        else:
            result = "rejected"

    seq = len(outcome.events)
    for event_type, payload in (
            ("validation", {"accepted": validation.accepted, "action": validation.action,
                            "basis": validation.basis,
                            "checks": [asdict(c) for c in validation.checks]} if validation else
             {"accepted": False, "action": "none", "checks": [],
              "note": "no proposal was filed"}),
            ("outcome", {"outcome": result, "applied": applied})):
        seq += 1
        store_event({"seq": seq, "type": event_type, "payload": payload})

    cost = None if adapter.scripted else estimate_cost_usd(adapter.model, outcome.usage)
    conn.execute(
        "UPDATE investigations SET status = 'completed', termination = %s, outcome = %s, "
        "proposal = %s, validation = %s, steps = %s, tool_calls = %s, input_tokens = %s, "
        "output_tokens = %s, cache_read_tokens = %s, cache_write_tokens = %s, cost_usd = %s, "
        "latency_ms = %s, finished_at = now() WHERE id = %s",
        (outcome.termination, result,
         json.dumps({**asdict(outcome.proposal),
                     "evidence": [asdict(outcome.evidence[e]) for e in outcome.proposal.evidence_ids
                                  if e in outcome.evidence]}) if outcome.proposal else None,
         json.dumps({"accepted": validation.accepted, "action": validation.action,
                     "basis": validation.basis, "applied": applied,
                     "checks": [asdict(c) for c in validation.checks]}) if validation else None,
         outcome.steps, outcome.tool_calls, outcome.usage.input_tokens,
         outcome.usage.output_tokens, outcome.usage.cache_read_tokens,
         outcome.usage.cache_write_tokens, cost, outcome.latency_ms, investigation_id))
    conn.commit()
    return get_investigation(conn, investigation_id)


def open_investigation(conn, case: Case, adapter: ModelAdapter) -> int:
    key, fingerprint = _subject_key_and_fingerprint(conn, case)
    investigation_id = conn.execute(
        "INSERT INTO investigations (kind, subject, subject_key, fingerprint, adapter, model, "
        "scripted, status) VALUES (%s, %s, %s, %s, %s, %s, %s, 'running') RETURNING id",
        (case.kind, json.dumps(asdict(case)), key, fingerprint, adapter.name, adapter.model,
         adapter.scripted)).fetchone()[0]
    conn.commit()
    return investigation_id


def _apply(conn, ctx: CaseContext, outcome: Outcome, validation: Validation,
           investigation_id: int) -> dict:
    """Carry out an ACCEPTED proposal. Only deterministic code runs here."""
    case, proposal = ctx.case, outcome.proposal
    if validation.action == "resolve_claim":
        pipeline.apply_claim_resolution(conn, case.reconciliation_id, proposal.value,
                                        investigation_id, proposal.rationale)
        return {"action": "resolve_claim", "reconciliation_id": case.reconciliation_id,
                "value": proposal.value}

    relationship = {"merge": "same_entity", "link_successor": "successor",
                    "link_distinct": "distinct"}[validation.action]
    a, b = case.entity_a, case.entity_b
    anchor_a = min(r.id for r in ctx.entity_records(a))
    anchor_b = min(r.id for r in ctx.entity_records(b))
    conn.execute(
        "INSERT INTO record_links (record_a, record_b, relationship, basis, investigation_id) "
        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (record_a, record_b) DO UPDATE SET "
        "relationship = EXCLUDED.relationship, basis = EXCLUDED.basis, "
        "investigation_id = EXCLUDED.investigation_id",
        (min(anchor_a, anchor_b), max(anchor_a, anchor_b), relationship, validation.basis,
         investigation_id))
    if validation.action != "merge":
        conn.commit()
        return {"action": validation.action, "relationship": relationship}
    kept = pipeline.merge_entities(conn, a, b)         # re-checks the tax-id rule in the database
    pipeline.reconcile_entities(conn, [kept])          # only the merged entity is recomputed
    return {"action": "merge", "kept_entity_id": kept, "absorbed_entity_id": b if kept == a else a}


# ------------------------------------------------------------- reading -----
_COLUMNS = ("id, kind, subject, subject_key, adapter, model, scripted, status, termination, "
            "outcome, proposal, validation, steps, tool_calls, input_tokens, output_tokens, "
            "cache_read_tokens, cache_write_tokens, cost_usd, latency_ms, started_at, finished_at")


def _row_to_dict(row) -> dict:
    out = dict(zip([c.strip() for c in _COLUMNS.split(",")], row))
    out["cost_usd"] = float(out["cost_usd"]) if out["cost_usd"] is not None else None
    return out


def get_investigation(conn, investigation_id: int) -> Optional[dict]:
    row = conn.execute(f"SELECT {_COLUMNS} FROM investigations WHERE id = %s",
                       (investigation_id,)).fetchone()
    return _row_to_dict(row) if row else None


def list_investigations(conn, limit: int = 50, offset: int = 0) -> list[dict]:
    return [_row_to_dict(r) for r in conn.execute(
        f"SELECT {_COLUMNS} FROM investigations ORDER BY id DESC LIMIT %s OFFSET %s",
        (limit, offset))]


# ------------------------------------------------ budget and accounting ----
def budget(conn) -> dict:
    """The spending limit of this database and what real-model runs have used of it.
    Scripted runs cost nothing and do not count."""
    spent = float(conn.execute(
        "SELECT coalesce(sum(cost_usd), 0) FROM investigations WHERE NOT scripted").fetchone()[0])
    limit = config.INVESTIGATION_BUDGET_USD
    return {"limit_usd": limit, "spent_usd": round(spent, 6),
            "remaining_usd": round(max(limit - spent, 0.0), 6)}


def running_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM investigations WHERE status = 'running'").fetchone()[0]


def usage(conn) -> dict:
    """Token and cost accounting over every stored investigation, by model."""
    rows = conn.execute(
        "SELECT model, adapter, scripted, count(*), coalesce(sum(input_tokens), 0), "
        "coalesce(sum(output_tokens), 0), coalesce(sum(cache_read_tokens), 0), "
        "coalesce(sum(cache_write_tokens), 0), sum(cost_usd) "
        "FROM investigations GROUP BY model, adapter, scripted ORDER BY scripted, model, adapter"
    ).fetchall()
    by_model = [{"model": model, "adapter": adapter, "scripted": scripted, "investigations": n,
                 "input_tokens": int(tokens_in), "output_tokens": int(tokens_out),
                 "cache_read_tokens": int(cache_read), "cache_write_tokens": int(cache_write),
                 "estimated_cost_usd": float(cost) if cost is not None else None}
                for model, adapter, scripted, n, tokens_in, tokens_out, cache_read, cache_write, cost
                in rows]
    totals = {key: sum(row[key] for row in by_model)
              for key in ("investigations", "input_tokens", "output_tokens",
                          "cache_read_tokens", "cache_write_tokens")}
    totals["estimated_cost_usd"] = round(sum(row["estimated_cost_usd"] or 0 for row in by_model), 6)
    return {"budget": budget(conn), "running": running_count(conn),
            "max_concurrent": config.INVESTIGATION_MAX_CONCURRENT,
            "totals": totals, "by_model": by_model}


def recover_interrupted(conn) -> int:
    """Close runs left 'running' by a process that died (the API runs them in its
    own background tasks). Only runs older than the per-run timeout are touched,
    so a run that is genuinely in flight elsewhere is left alone."""
    closed = conn.execute(
        "UPDATE investigations SET status = 'completed', termination = 'interrupted', "
        "outcome = 'failed', validation = %s, finished_at = now() "
        "WHERE status = 'running' AND started_at < now() - make_interval(secs => %s) RETURNING id",
        (json.dumps({"error": "the process running this investigation stopped before it finished"}),
         config.INVESTIGATION_TIMEOUT_SECONDS + 60)).fetchall()
    conn.commit()
    return len(closed)


def get_events(conn, investigation_id: int, after: int = 0) -> list[dict]:
    return [{"seq": seq, "type": event_type, "payload": payload, "at": at}
            for seq, event_type, payload, at in conn.execute(
                "SELECT seq, type, payload, at FROM investigation_events "
                "WHERE investigation_id = %s AND seq > %s ORDER BY seq", (investigation_id, after))]


def run_queue(conn, adapter: ModelAdapter, limit: int = 50, kinds=("identity", "claim"),
              limits: Optional[Limits] = None,
              on_progress: Optional[Callable[[dict], None]] = None,
              max_cost_usd: Optional[float] = None) -> dict:
    """Investigate the selected cases one after another.

    Identity cases go first: a merge changes which value conflicts exist. A merge
    also changes the identity queue itself (the pair "B vs C" becomes "A+B vs C"
    once B was merged into A), so identity cases are selected again after every
    pass that merged something, up to INVESTIGATION_MAX_PASSES.

    `limit` caps the investigations per kind. One failed investigation is
    recorded and the queue continues; several in a row stop it (the adapter is
    probably broken, and every further call would cost money for nothing).
    `on_progress` is called before and after each investigation.
    """
    summary: dict = {"adapter": adapter.name, "model": adapter.model, "scripted": adapter.scripted,
                     "funnel": {}, "investigations": [], "stopped": None}
    spent, failures_in_a_row = 0.0, 0
    failed: list[Case] = []

    def notify(phase: str, **fields) -> None:
        if on_progress is not None:
            on_progress({"phase": phase, "spent_usd": round(spent, 4), **fields})

    for kind in kinds:
        select = select_identity_cases if kind == "identity" else select_claim_cases
        passes = config.INVESTIGATION_MAX_PASSES if kind == "identity" else 1
        done = 0
        for pass_number in range(1, passes + 1):
            if pass_number > 1 and (summary["stopped"] or done >= limit):
                break
            cases, selected = select(conn, max(limit - done, 0))
            cases = [c for c in cases if c not in failed]    # no retry of a crash within one run
            if pass_number == 1:
                funnel = summary["funnel"][kind] = {**selected, "passes": 0, "investigated": 0,
                                                    "absorbed_by_earlier_merge": 0,
                                                    "reselected_after_merges": 0, "not_reached": 0}
            else:
                funnel["reselected_after_merges"] += len(cases)
            if not cases:
                break
            funnel["passes"] = pass_number
            merged_in_this_pass = False
            for index, case in enumerate(cases, start=1):
                if summary["stopped"]:
                    funnel["not_reached"] += 1
                    continue
                if kind == "identity" and not _entities_exist(conn, case):
                    funnel["absorbed_by_earlier_merge"] += 1     # picked up again by the next pass
                    continue
                if not adapter.scripted and budget(conn)["remaining_usd"] <= 0:
                    summary["stopped"] = (f"the inference budget of "
                                          f"${config.INVESTIGATION_BUDGET_USD:.2f} is used up")
                    funnel["not_reached"] += 1
                    continue
                investigation_id = open_investigation(conn, case, adapter)
                notify("started", kind=kind, index=index, total=len(cases), pass_number=pass_number,
                       case=case, investigation_id=investigation_id)
                try:
                    row = investigate(conn, case, adapter, limits, investigation_id)
                    failures_in_a_row = 0
                except Exception as error:               # keep the trace, keep going
                    row = _record_failure(conn, investigation_id, error)
                    failures_in_a_row += 1
                    failed.append(case)
                summary["investigations"].append(row)
                funnel["investigated"] += 1
                done += 1
                spent += float(row["cost_usd"] or 0)
                merged_in_this_pass |= ((row["validation"] or {}).get("applied") or {}).get("action") == "merge"
                notify("finished", kind=kind, index=index, total=len(cases), pass_number=pass_number,
                       case=case, investigation_id=investigation_id, investigation=row)
                if failures_in_a_row >= config.INVESTIGATION_MAX_CONSECUTIVE_FAILURES:
                    summary["stopped"] = f"{failures_in_a_row} investigations failed in a row"
                elif max_cost_usd is not None and spent >= max_cost_usd:
                    summary["stopped"] = f"estimated cost reached the limit of ${max_cost_usd:.2f}"
            if not merged_in_this_pass:
                break                                    # nothing changed: a new pass would select nothing new
    return summary


def _record_failure(conn, investigation_id: int, error: Exception) -> dict:
    """Close an investigation that raised, so its row and trace remain readable."""
    conn.rollback()
    # A run that crashed has still used tokens. The model turns it completed are
    # in its stored events; account for them, so the budget sees failed runs too.
    steps, tokens_in, tokens_out = conn.execute(
        "SELECT count(*), coalesce(sum((payload->>'input_tokens')::int), 0), "
        "coalesce(sum((payload->>'output_tokens')::int), 0) FROM investigation_events "
        "WHERE investigation_id = %s AND type = 'model_turn'", (investigation_id,)).fetchone()
    model, scripted = conn.execute("SELECT model, scripted FROM investigations WHERE id = %s",
                                   (investigation_id,)).fetchone()
    cost = None if scripted else estimate_cost_usd(model, Usage(int(tokens_in), int(tokens_out)))
    conn.execute(
        "UPDATE investigations SET status = 'completed', termination = 'error', outcome = 'failed', "
        "validation = %s, steps = %s, input_tokens = %s, output_tokens = %s, cost_usd = %s, "
        "finished_at = now() WHERE id = %s AND status = 'running'",
        (json.dumps({"error": f"{type(error).__name__}: {error}"}), steps, int(tokens_in),
         int(tokens_out), cost, investigation_id))
    conn.commit()
    return get_investigation(conn, investigation_id)


def _entities_exist(conn, case: Case) -> bool:
    return conn.execute("SELECT count(*) FROM entities WHERE id = ANY(%s)",
                        ([case.entity_a, case.entity_b],)).fetchone()[0] == 2
