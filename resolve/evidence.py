"""Evidence verification: is a claim actually supported by its source text?

Three independent checks. A claim is 'verified' only if all three pass.

  span   the stored quote is exactly the text at the stored offsets
  value  re-reading the quote reproduces the claimed value
  hash   the source document has not changed since it was ingested
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .normalize import normalize_value


def content_hash(raw_text: str) -> str:
    return hashlib.sha256(raw_text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class EvidenceCheck:
    span_ok: bool
    value_ok: bool
    hash_ok: bool

    @property
    def verified(self) -> bool:
        return self.span_ok and self.value_ok and self.hash_ok


def verify_span(raw_text: str, span_start: int, span_end: int, quote: str) -> bool:
    return 0 <= span_start < span_end <= len(raw_text) and raw_text[span_start:span_end] == quote


def verify_value(attribute: str, quote: str, value_norm: str) -> bool:
    value = normalize_value(attribute, quote)
    return value is not None and value.text == value_norm


def verify_claim(raw_text: str, stored_hash: str, attribute: str, value_norm: str,
                 span_start: int, span_end: int, quote: str) -> EvidenceCheck:
    return EvidenceCheck(
        span_ok=verify_span(raw_text, span_start, span_end, quote),
        value_ok=verify_value(attribute, quote, value_norm),
        hash_ok=content_hash(raw_text) == stored_hash,
    )


def quote_appears_in(raw_text: str, quote: str) -> bool:
    """Used to check citations proposed by the AI harness: the quote must be
    found verbatim (ignoring runs of whitespace) in the cited document."""
    squash = lambda s: " ".join(s.split())
    needle = squash(quote)
    return bool(needle) and needle in squash(raw_text)
