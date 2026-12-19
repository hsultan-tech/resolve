"""Database connection and schema setup.

Set RESOLVE_DATABASE_URL to use your own PostgreSQL. Otherwise an embedded
PostgreSQL (the `pgserver` package: real server binaries, no install) is
started in ~/.cache/resolve/pgdata.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import conninfo, sql

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
ALL_TABLES = ("record_links, investigation_events, investigations, reconciliations, "
              "match_edges, entity_records, entities, claims, blocking_keys, source_records")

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


def create_database(server_url: str, name: str) -> str:
    """Create an EMPTY database called `name` (replacing one of that name) on the
    server `server_url` points at, apply the schema, and return its URL.

    Used by the evaluation so that every run and every arm has a database of its
    own: two evaluations in two terminals, or an evaluation and the serving API,
    can never truncate each other's tables."""
    with psycopg.connect(server_url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = conninfo.make_conninfo(server_url, dbname=name)
    with psycopg.connect(url) as conn:
        apply_schema(conn)
    return url


def drop_database(server_url: str, name: str) -> None:
    with psycopg.connect(server_url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
