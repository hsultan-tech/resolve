"""A small client for the Resolve HTTP API.

Standard library only (urllib, json), so it can be copied into any service.
It knows the API's contract and nothing about its implementation.

    client = ResolveClient("http://127.0.0.1:8000")
    result = client.ingest(document)                 # idempotent; safe to retry
    for fact in client.facts(result["entity_id"]):
        value = published_value(fact)                # None unless the fact is RESOLVED

Three rules a consumer must keep, and this client makes easy to keep:

  1. An abstention is an answer. `published_value` returns None for
     UNRESOLVED and INSUFFICIENT_EVIDENCE; never substitute a candidate.
  2. Ingestion is idempotent on (source_system, external_id). Retry freely
     after a timeout; a 409 `document_conflict` means the id is taken by
     different text and must not be retried.
  3. An investigation is a request, not a guarantee. It may be refused
     (no model, budget used up, too many running), may fail, and may abstain.
     None of these changes any data.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional

RESOLVED = "RESOLVED"
ABSTENTIONS = ("UNRESOLVED", "INSUFFICIENT_EVIDENCE")
# refusals that may succeed later without any change on our side
RETRY_LATER = ("too_many_running",)


class ResolveError(Exception):
    """The API could not be reached, or answered with something unexpected."""


class ResolveRefused(ResolveError):
    """The API understood the request and declined it. `error` is its machine-
    readable reason (e.g. document_conflict, investigation_unavailable,
    budget_exhausted, too_many_running, unknown_model); `details` is the body."""

    def __init__(self, status: int, error: str, details: dict):
        super().__init__(f"{status} {error}")
        self.status, self.error, self.details = status, error, details


def published_value(fact: dict) -> Optional[str]:
    """The canonical value of a fact, or None when Resolve abstained."""
    return fact["resolved_value"] if fact["status"] == RESOLVED else None


def evidence_of(fact: dict) -> list[dict]:
    """Where a published value comes from: record, character span, exact quote,
    and whether the quote still verifies against the stored document."""
    return [{"record_id": e["record_id"], "span": [e["span_start"], e["span_end"]],
             "quote": e["quote"], "verified": e["verified"]} for e in fact["supporting"]]


class ResolveClient:
    def __init__(self, base_url: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    # ------------------------------------------------------------ transport --
    def _call(self, method: str, path: str, body: Optional[dict] = None,
              query: Optional[dict] = None):
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method,
                                         headers={"content-type": "application/json",
                                                  "accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8", "replace")
            try:
                details = json.loads(raw)
            except ValueError:
                details = {"detail": raw}
            reason = details.get("error") if isinstance(details, dict) else None
            if reason is None and isinstance(details, dict):
                reason = {404: "not_found", 422: "invalid_request"}.get(error.code, "http_error")
            raise ResolveRefused(error.code, reason or "http_error",
                                 details if isinstance(details, dict) else {"detail": details})
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise ResolveError(f"cannot reach Resolve at {self.base_url}: {error}") from error

    # ------------------------------------------------------------ documents --
    def ingest(self, document: dict) -> dict:
        """Send one document. Returns the API's IngestResult: the record id,
        `created` (False if it was already stored), the entity it belongs to,
        that entity's facts, and the questions still open about it."""
        return self._call("POST", "/records", document)

    def record(self, record_id: int) -> dict:
        return self._call("GET", f"/records/{record_id}")

    # ------------------------------------------------------------- entities --
    def search(self, text: str, limit: int = 20) -> list[dict]:
        return self._call("GET", "/entities", query={"q": text, "limit": limit})

    def entity(self, entity_id: int) -> dict:
        return self._call("GET", f"/entities/{entity_id}")

    def facts(self, entity_id: int) -> list[dict]:
        """Every fact of an entity with its verdict, evidence and conflicts."""
        return self._call("GET", f"/entities/{entity_id}/reconciliations")

    def stats(self) -> dict:
        return self._call("GET", "/stats")

    # -------------------------------------------------------- investigations --
    def availability(self) -> dict:
        return self._call("GET", "/investigations/availability")

    def usage(self) -> dict:
        return self._call("GET", "/investigations/usage")

    def open_questions(self, limit: int = 20) -> list[dict]:
        return self._call("GET", "/investigations/queue", query={"limit": limit})["cases"]

    def investigate(self, case: dict, model: Optional[str] = None) -> dict:
        """Ask for one open question to be investigated. Returns at once with
        the run (status 'running'); follow it with `wait`. Raises
        ResolveRefused when the server declines."""
        body = {k: case.get(k) for k in ("kind", "entity_a", "entity_b", "reconciliation_id")}
        if model:
            body["model"] = model
        return self._call("POST", "/investigations", body)

    def investigation(self, investigation_id: int) -> dict:
        return self._call("GET", f"/investigations/{investigation_id}")

    def events(self, investigation_id: int, after: int = 0) -> list[dict]:
        return self._call("GET", f"/investigations/{investigation_id}/events",
                          query={"after": after})

    def wait(self, investigation_id: int, on_event: Optional[Callable[[dict], None]] = None,
             timeout: float = 240.0, poll_seconds: float = 1.0) -> dict:
        """Follow a run until it is completed; returns the finished run. Each
        stored trace event is passed to `on_event` once, in order."""
        deadline = time.monotonic() + timeout
        seen = 0
        while True:
            for event in self.events(investigation_id, after=seen):
                seen = event["seq"]
                if on_event:
                    on_event(event)
            run = self.investigation(investigation_id)
            if run["status"] != "running":
                for event in self.events(investigation_id, after=seen):
                    seen = event["seq"]
                    if on_event:
                        on_event(event)
                return run
            if time.monotonic() > deadline:
                raise ResolveError(f"investigation {investigation_id} still running after "
                                   f"{timeout:.0f}s; it may still finish - read it again later")
            time.sleep(poll_seconds)
