"""HTTP API. Thin: every endpoint is a call into pipeline.py or queries.py."""
from __future__ import annotations

from typing import Iterator, Optional

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request

from . import pipeline, queries
from .models import (EntityOut, EntitySummary, IngestResult, ReconciliationOut, RecordIn,
                     RecordOut, StatsOut)


def create_app(database_url: str) -> FastAPI:
    app = FastAPI(
        title="Resolve",
        description="Entity resolution and evidence reconciliation. "
                    "All data in this system is synthetic.",
        version="0.1.0",
    )
    app.state.database_url = database_url

    def db(request: Request) -> Iterator[psycopg.Connection]:
        # One short-lived connection per request. Fine for a prototype;
        # a pool is the first thing to add under real load.
        with psycopg.connect(request.app.state.database_url) as conn:
            yield conn

    @app.post("/records", response_model=IngestResult)
    def ingest_record(record: RecordIn, conn: psycopg.Connection = Depends(db)):
        """Ingest one document. Idempotent on (source_system, external_id)."""
        result = pipeline.ingest_incremental(conn, record)
        result["reconciliations"] = queries.entity_reconciliations(conn, result["entity_id"])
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

    return app
