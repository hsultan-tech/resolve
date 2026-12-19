"""HTTP API. Thin: every endpoint is a call into pipeline.py or queries.py."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Callable, Iterator, Optional

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from . import config, pipeline, queries
from .investigate import service as investigations
from .investigate.adapters.anthropic_adapter import AnthropicAdapter
from .investigate.types import AdapterUnavailable, Case, ModelAdapter
from .models import (CaseOut, EntityOut, EntitySummary, GraphOut, IngestResult,
                     InvestigationAvailability, InvestigationEventOut, InvestigationOut,
                     InvestigationRequest, ModelOption, QueueOut, ReconciliationOut, RecordIn,
                     RecordOut, StatsOut, UsageOut)

log = logging.getLogger("resolve.api")


def create_app(database_url: str,
               adapter_factory: Callable[[], ModelAdapter] = AnthropicAdapter.from_environment
               ) -> FastAPI:
    """`adapter_factory` returns the model adapter for investigations. The default
    needs real credentials and raises AdapterUnavailable without them; tests pass
    a scripted adapter (and every result is then labelled scripted)."""
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Runs live in this process's background tasks; one left 'running' by a
        # process that stopped would otherwise stay 'running' forever.
        with psycopg.connect(database_url) as conn:
            closed = investigations.recover_interrupted(conn)
        if closed:
            log.warning("closed %s investigation(s) left running by a stopped process", closed)
        yield

    app = FastAPI(
        title="Resolve",
        description="Entity resolution and evidence reconciliation. "
                    "All data in this system is synthetic.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.database_url = database_url
    admission = threading.Lock()      # check-then-open of a run must not interleave

    def db(request: Request) -> Iterator[psycopg.Connection]:
        # One short-lived connection per request. Fine for a prototype;
        # a pool is the first thing to add under real load.
        with psycopg.connect(request.app.state.database_url) as conn:
            yield conn

    @app.post("/records", response_model=IngestResult,
              responses={409: {"description": "document_conflict: same id, different text"}})
    def ingest_record(record: RecordIn, conn: psycopg.Connection = Depends(db)):
        """Ingest one document. Idempotent on (source_system, external_id): the
        same document again changes nothing and answers `created: false`. The
        same id with DIFFERENT text is refused (409 `document_conflict`) -
        stored documents are immutable, because evidence points into them."""
        try:
            result = pipeline.ingest_incremental(conn, record)
        except pipeline.DocumentConflict as conflict:
            return JSONResponse(status_code=409, content={
                "error": "document_conflict", "record_id": conflict.record_id,
                "stored_content_hash": conflict.stored_hash,
                "sent_content_hash": conflict.sent_hash,
                "detail": "this document id is already stored with different text; "
                          "send a revised document under a new external_id"})
        result["reconciliations"] = queries.entity_reconciliations(conn, result["entity_id"])
        result["open_cases"] = [asdict(c) for c in
                                investigations.cases_for_entity(conn, result["entity_id"])]
        return result

    @app.get("/entities", response_model=list[EntitySummary])
    def list_entities(q: Optional[str] = None, limit: int = Query(50, le=500),
                      offset: int = 0, conn: psycopg.Connection = Depends(db)):
        return queries.search_entities(conn, q, limit, offset)

    @app.get("/entities/{entity_id}", response_model=EntityOut)
    def get_entity(entity_id: int, conn: psycopg.Connection = Depends(db)):
        entity = queries.get_entity(conn, entity_id)
        if entity is None:
            raise HTTPException(404, "entity not found")
        return entity

    @app.get("/entities/{entity_id}/reconciliations", response_model=list[ReconciliationOut])
    def get_entity_reconciliations(entity_id: int, conn: psycopg.Connection = Depends(db)):
        if queries.get_entity(conn, entity_id) is None:
            raise HTTPException(404, "entity not found")
        return queries.entity_reconciliations(conn, entity_id)

    @app.get("/reconciliations", response_model=list[ReconciliationOut])
    def list_reconciliations(status: Optional[str] = None,
                             contradiction_type: Optional[str] = None,
                             limit: int = Query(50, le=500), offset: int = 0,
                             conn: psycopg.Connection = Depends(db)):
        """The work queue: e.g. ?status=UNRESOLVED."""
        return queries.list_reconciliations(conn, status, contradiction_type, limit, offset)

    @app.get("/records/{record_id}", response_model=RecordOut)
    def get_record(record_id: int, conn: psycopg.Connection = Depends(db)):
        record = queries.get_record(conn, record_id)
        if record is None:
            raise HTTPException(404, "record not found")
        return record

    @app.get("/stats", response_model=StatsOut)
    def get_stats(conn: psycopg.Connection = Depends(db)):
        return queries.stats(conn)

    @app.get("/entities/{entity_id}/graph", response_model=GraphOut)
    def get_entity_graph(entity_id: int, conn: psycopg.Connection = Depends(db)):
        """Records, values and the evidence relationships between them."""
        graph = queries.entity_graph(conn, entity_id)
        if graph is None:
            raise HTTPException(404, "entity not found")
        return graph

    # ------------------------------------------------------ investigations --
    def unavailable(error: Exception) -> JSONResponse:
        return JSONResponse(status_code=503, content={
            "error": "investigation_unavailable", "detail": str(error)})

    def refused(status: int, error: str, **details) -> JSONResponse:
        return JSONResponse(status_code=status, content={"error": error, **details})

    @app.get("/investigations/availability", response_model=InvestigationAvailability)
    def investigation_availability(conn: psycopg.Connection = Depends(db)):
        """Is a model configured, which models may be chosen, and what are the limits?
        Nothing is simulated when no model is configured."""
        limits = dict(
            models=[ModelOption(id=name, input_usd_per_mtok=prices[0], output_usd_per_mtok=prices[1],
                                is_default=name == config.INVESTIGATION_MODEL)
                    for name, prices in config.MODEL_PRICES_PER_MTOK.items()],
            prompt_version=config.INVESTIGATION_PROMPT,
            max_concurrent=config.INVESTIGATION_MAX_CONCURRENT,
            running=investigations.running_count(conn), budget=investigations.budget(conn))
        try:
            adapter = adapter_factory()
        except AdapterUnavailable as error:
            return InvestigationAvailability(available=False, reason=str(error), **limits)
        return InvestigationAvailability(available=True, adapter=adapter.name, model=adapter.model,
                                         scripted=adapter.scripted, **limits)

    @app.get("/investigations/usage", response_model=UsageOut)
    def investigation_usage(conn: psycopg.Connection = Depends(db)):
        """Token and cost accounting, the budget, and how many runs are in flight."""
        return investigations.usage(conn)

    @app.get("/investigations/queue", response_model=QueueOut)
    def investigation_queue(limit: int = Query(20, le=200),
                            conn: psycopg.Connection = Depends(db)):
        """The cases selected for investigation, and the funnel that selected them."""
        identity, identity_funnel = investigations.select_identity_cases(conn, limit)
        claims, claim_funnel = investigations.select_claim_cases(conn, limit)
        return QueueOut(funnel={"identity": identity_funnel, "claim": claim_funnel},
                        cases=[CaseOut(**asdict(c)) for c in identity + claims])

    @app.post("/investigations", response_model=InvestigationOut, status_code=202,
              responses={503: {"description": "No model credentials: investigation_unavailable"},
                         422: {"description": "unknown_model, or the case cannot be investigated"},
                         429: {"description": "too_many_running: the concurrency limit is reached"},
                         409: {"description": "budget_exhausted: the inference budget is used up"}})
    def start_investigation(body: InvestigationRequest, background: BackgroundTasks,
                            conn: psycopg.Connection = Depends(db)):
        """Start one investigation. Returns at once; follow it with
        GET /investigations/{id}/events?after=<seq>."""
        case = Case(body.kind, body.entity_a if body.entity_a is not None else 0,
                    body.entity_b, body.reconciliation_id)
        if body.kind == "claim" and body.reconciliation_id is not None:
            row = conn.execute("SELECT entity_id FROM reconciliations WHERE id = %s",
                               (body.reconciliation_id,)).fetchone()
            case = Case("claim", row[0] if row else 0, None, body.reconciliation_id)
        problem = investigations.validate_case(conn, case)
        if problem:
            raise HTTPException(404 if "not found" in problem else 422, problem)
        if body.model is not None and body.model not in config.MODEL_PRICES_PER_MTOK:
            return refused(422, "unknown_model", model=body.model,
                           allowed=sorted(config.MODEL_PRICES_PER_MTOK))
        try:
            adapter = adapter_factory()
        except AdapterUnavailable as error:
            return unavailable(error)
        if body.model and hasattr(adapter, "with_model"):
            adapter = adapter.with_model(body.model)

        # Admission control. The lock makes "count, then open" one step, so two
        # requests arriving together cannot both take the last free slot.
        with admission:
            running = investigations.running_count(conn)
            if running >= config.INVESTIGATION_MAX_CONCURRENT:
                return refused(429, "too_many_running", running=running,
                               max_concurrent=config.INVESTIGATION_MAX_CONCURRENT)
            spending = investigations.budget(conn)
            if not adapter.scripted and spending["remaining_usd"] <= 0:
                return refused(409, "budget_exhausted", **spending)
            investigation_id = investigations.open_investigation(conn, case, adapter)

        def run() -> None:
            with psycopg.connect(app.state.database_url) as worker:
                try:
                    investigations.investigate(worker, case, adapter,
                                               investigation_id=investigation_id)
                except Exception:              # already recorded on the investigation row
                    log.exception("investigation %s failed", investigation_id)

        background.add_task(run)
        return investigations.get_investigation(conn, investigation_id)

    @app.get("/investigations", response_model=list[InvestigationOut])
    def list_investigations(limit: int = Query(50, le=500), offset: int = 0,
                            conn: psycopg.Connection = Depends(db)):
        return investigations.list_investigations(conn, limit, offset)

    @app.get("/investigations/{investigation_id}", response_model=InvestigationOut)
    def get_investigation(investigation_id: int, conn: psycopg.Connection = Depends(db)):
        investigation = investigations.get_investigation(conn, investigation_id)
        if investigation is None:
            raise HTTPException(404, "investigation not found")
        return investigation

    @app.get("/investigations/{investigation_id}/events",
             response_model=list[InvestigationEventOut])
    def get_investigation_events(investigation_id: int, after: int = 0,
                                 conn: psycopg.Connection = Depends(db)):
        """The execution trace. Events are stored as the run proceeds, so polling
        with ?after=<last seq seen> streams a live investigation."""
        if investigations.get_investigation(conn, investigation_id) is None:
            raise HTTPException(404, "investigation not found")
        return investigations.get_events(conn, investigation_id, after)

    return app
