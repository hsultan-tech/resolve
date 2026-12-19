"""Database connection and schema setup.

Set RESOLVE_DATABASE_URL to use your own PostgreSQL. Otherwise an embedded
PostgreSQL (the `pgserver` package: real server binaries, no install) is
started in ~/.cache/resolve/pgdata.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
ALL_TABLES = ("reconciliations, match_edges, entity_records, entities, "
              "claims, blocking_keys, source_records")

_embedded_servers = {}   # pgdata path -> server handle (kept alive for the process)


def start_embedded(pgdata: str) -> str:
    """Start (or attach to) an embedded PostgreSQL and return its connection URL.
    The data directory must not contain spaces (a pgserver limitation)."""
    import pgserver

    pgdata = os.path.expanduser(pgdata)
    if pgdata not in _embedded_servers:
        os.makedirs(pgdata, exist_ok=True)
        _embedded_servers[pgdata] = pgserver.get_server(pgdata, cleanup_mode="stop")
    return _embedded_servers[pgdata].get_uri()


def database_url() -> str:
    url = os.environ.get("RESOLVE_DATABASE_URL")
    if url:
        return url
    return start_embedded(os.environ.get("RESOLVE_PGDATA", "~/.cache/resolve/pgdata"))


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or database_url())


def apply_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA_FILE.read_text())
    conn.commit()


def reset(conn: psycopg.Connection) -> None:
    """Delete all data. Used by tests and the evaluation runner."""
    conn.execute(f"TRUNCATE {ALL_TABLES} RESTART IDENTITY CASCADE")
    conn.commit()
