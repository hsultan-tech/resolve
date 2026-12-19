"""Run the API:  python -m resolve.serve [--port 8000]"""
from __future__ import annotations

import argparse

import uvicorn

from . import db
from .api import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the Resolve API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    url = db.database_url()
    with db.connect(url) as conn:
        db.apply_schema(conn)
    uvicorn.run(create_app(url), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
