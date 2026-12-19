"""Shared fixtures. Integration tests run against a real PostgreSQL:
set RESOLVE_TEST_DATABASE_URL to use your own (it will be wiped), otherwise a
throwaway embedded server is started for the test session."""
from __future__ import annotations

import os
import shutil
import tempfile

import pytest

from resolve import db


@pytest.fixture(scope="session")
def database_url():
    url = os.environ.get("RESOLVE_TEST_DATABASE_URL")
    if url:
        with db.connect(url) as conn:
            db.apply_schema(conn)
        yield url
        return

    import pgserver

    pgdata = tempfile.mkdtemp(prefix="rt-")          # short path, no spaces
    server = pgserver.get_server(pgdata, cleanup_mode="stop")
    try:
        url = server.get_uri()
        with db.connect(url) as conn:
            db.apply_schema(conn)
        yield url
    finally:
        server.cleanup()
        shutil.rmtree(pgdata, ignore_errors=True)


@pytest.fixture
def conn(database_url):
    """A connection to an EMPTY database."""
    with db.connect(database_url) as connection:
        db.reset(connection)
        yield connection
