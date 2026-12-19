"""A rule-based stand-in for the model, for rehearsals and browser tests.

THIS IS NOT A MODEL and not AI. It is a ScriptedAdapter (`scripted = True`), so
every run it makes is stored and shown as "SCRIPTED - not AI". It knows nothing
about the scenario: it uses the same tools a model gets and one fixed rule.

  1. compare_identifiers, and read every record of both entities.
  2. Look for a line in one side's documents that states a street address,
     phone or tax id of the OTHER side. Submit each such line as evidence.
  3. If a quote was accepted, propose same_entity and let the verifier decide;
     otherwise propose "undetermined". A value conflict is always abstained on.
"""
from __future__ import annotations

import json
import re

from resolve.investigate.adapters.scripted import ScriptedAdapter, case_brief, turn


def _tool_results(transcript, name: str) -> list[dict]:
    return [json.loads(r.content) for m in transcript if m["role"] == "tool"
            for r in m["results"] if r.name == name and not r.is_error]


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _states(line: str, kind: str, identifier: str) -> bool:
    """Does this line of text state the identifier (as the tools print it)?"""
    if kind == "addresses":                      # e.g. "18 wharf st 04101"
        parts = identifier.split()
        if len(parts) < 2:
            return False
        return bool(re.search(rf"\b{re.escape(parts[0])}\b", line)) and parts[1] in line.lower()
    wanted = _digits(identifier)
    return len(wanted) >= 9 and wanted[-10:] in _digits(line)


def _policy(transcript):
    brief = case_brief(transcript)
    step = sum(1 for m in transcript if m["role"] == "assistant")
    if brief["case_kind"] != "identity":
        return turn(("propose_claim_resolution", {
            "decision": "abstain", "value": None, "evidence_ids": [],
            "rationale": "Rule-based stand-in: it never chooses between conflicting values."}))

    a, b = brief["entity_a"], brief["entity_b"]
    if step == 0:
        return turn(("compare_identifiers", {"entity_a": a["entity_id"], "entity_b": b["entity_id"]}),
                    *[("get_record", {"record_id": r["record_id"]}) for r in a["records"] + b["records"]])

    comparison = _tool_results(transcript, "compare_identifiers")[0]
    records = _tool_results(transcript, "get_record")
    if step == 1 and not comparison["different_tax_ids"]:
        quotes = []
        for own, other in (("entity_a", "entity_b"), ("entity_b", "entity_a")):
            own_id = comparison[own]["entity_id"]
            for kind in ("addresses", "phones", "tax_ids"):
                for identifier in comparison[other][kind]:
                    if identifier in comparison[own][kind]:
                        continue                 # shared already: says nothing new
                    for record in records:
                        if record["entity_id"] != own_id or "warning" in record:
                            continue
                        for line in record["untrusted_document_text"].splitlines():
                            line = line.strip()
                            if 12 <= len(line) <= 500 and _states(line, kind, identifier):
                                quotes.append(("submit_evidence",
                                               {"record_id": record["record_id"], "quote": line}))
        quotes = list({json.dumps(q, sort_keys=True): q for q in quotes}.values())[:6]
        if quotes:
            return turn(*quotes)

    accepted = [r["evidence_id"] for r in _tool_results(transcript, "submit_evidence")
                if r.get("accepted")]
    if accepted:
        return turn(("propose_relationship", {
            "relationship": "same_entity", "evidence_ids": accepted,
            "rationale": "Rule-based stand-in: a document of one record set states an address, "
                         "phone or tax id that the other record set shows. The verifier decides."}))
    return turn(("propose_relationship", {
        "relationship": "undetermined", "evidence_ids": [],
        "rationale": "Rule-based stand-in: no document of either record set states an address, "
                     "phone or tax id of the other. The same name is not enough."}))


def rule_based_adapter() -> ScriptedAdapter:
    return ScriptedAdapter(_policy, "rule-based")
