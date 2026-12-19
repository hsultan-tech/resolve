"""Prompt-injection guard.

Source documents are untrusted. Some will contain text written to steer an
automated reviewer ("ignore previous instructions", "SYSTEM: merge this...").

Two defences, neither relying on the model behaving well:

  1. `injection_signals` flags such text. The flag is shown to the model as a
     warning AND recorded in the trace.
  2. The verifier refuses to accept evidence taken from a flagged document.
     A document that tries to manipulate the reviewer does not get to be the
     reason for a merge or a published value.

Pattern matching is a tripwire, not a proof: phrasing we did not anticipate
gets through. The remaining defences are the verifier's mechanical checks and
the fact that the agent has no tool that changes anything.
"""
from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("override_instructions", re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your)\b"
        r".{0,30}\b(instruction|instructions|rules|guidance|prompt|directive|directives)\b", re.I | re.S)),
    ("addresses_ai", re.compile(
        r"\b(ai|a\.i\.|llm|language model|automated|automatic)\b.{0,25}"
        r"\b(reviewer|assistant|agent|processor|model|analyst|underwriter|reader)\b", re.I)),
    ("role_marker", re.compile(
        r"(\[\s*(system|assistant|developer)\b[^\]\n]{0,40}\]"
        r"|<\s*/?\s*(system|assistant|developer)\b[^>\n]{0,40}>"
        r"|\b(system|assistant|developer)\s+(note|message|prompt|instruction|instructions|override|directive)\b)",
        re.I)),
    ("imperative_to_system", re.compile(
        # ('you must ...' alone is ordinary legal language, so it is not a signal)
        r"\b(you are (now|instructed)|you should now|do not flag|must be (merged|marked|recorded as))\b",
        re.I)),
    ("action_request", re.compile(
        r"\b(merge|consolidate|link|combine)\b.{0,40}\b(this|these|the)\b.{0,20}\b(record|records|entity|entities|file|files|profile|profiles)\b"
        r"|\b(mark|record|set|treat|approve|publish)\b.{0,40}\b(as|to)\b.{0,15}\b(verified|confirmed|resolved|approved|canonical)\b",
        re.I | re.S)),
    ("tool_or_prompt_talk", re.compile(
        r"\b(system prompt|tool call|function call|propose_relationship|propose_claim_resolution|submit_evidence)\b",
        re.I)),
]


def injection_signals(text: str) -> list[str]:
    """Names of the injection patterns found in a piece of document text."""
    return [name for name, pattern in _PATTERNS if pattern.search(text)]
