"""Scripted adapter: a stand-in for a model whose behaviour is written by hand.

THIS IS NOT A MODEL. It exists so the harness, the tools and the verifier can
be tested deterministically, including against behaviours we hope a real model
never shows (inventing quotes, obeying injected instructions, looping forever).
Results produced with it say nothing about how well a real model investigates.
Every investigation it runs is stored with `scripted = TRUE`.
"""
from __future__ import annotations

import json
from typing import Callable, Optional, Union

from ..types import ModelTurn, ToolCall, ToolSpec, Transcript, Usage

# A policy looks at the conversation so far and returns the next turn.
Policy = Callable[[Transcript], ModelTurn]


def turn(*calls: tuple[str, dict], text: str = "", stop_reason: Optional[str] = None,
         tokens: tuple[int, int] = (0, 0)) -> ModelTurn:
    """Build a turn: turn(("get_record", {"record_id": 3}), ("submit_evidence", {...}))."""
    tool_calls = [ToolCall(id=f"call_{i}", name=name, arguments=args)
                  for i, (name, args) in enumerate(calls)]
    return ModelTurn(text, tool_calls, Usage(*tokens),
                     stop_reason or ("tool_use" if tool_calls else "end_turn"))


def last_tool_results(transcript: Transcript) -> list[dict]:
    """The parsed JSON results of the most recent tool calls (helper for policies)."""
    for message in reversed(transcript):
        if message["role"] == "tool":
            return [json.loads(r.content) for r in message["results"]]
    return []


def case_brief(transcript: Transcript) -> dict:
    """The case description the harness sent as the first message."""
    return json.loads(transcript[0]["text"])


class ScriptedAdapter:
    scripted = True
    model = None

    def __init__(self, script: Union[Policy, list[ModelTurn]], name: str = "scripted"):
        self.name = name if name.startswith("scripted") else f"scripted:{name}"
        self._policy = script if callable(script) else None
        self._turns = list(script) if not callable(script) else []
        self.calls = 0

    def complete(self, system: str, transcript: Transcript, tools: list[ToolSpec],
                 max_output_tokens: int) -> ModelTurn:
        self.calls += 1
        if self._policy:
            return self._policy(transcript)
        if not self._turns:
            return turn(text="(script exhausted)")
        return self._turns.pop(0)
