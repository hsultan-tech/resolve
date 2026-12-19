"""Selective AI investigation.

The model is used for one thing: reading the free text that the deterministic
rules cannot interpret, on the few cases the rules could not decide.

  types.py     provider-neutral message / tool / proposal types
  context.py   an in-memory snapshot of one case (everything the agent may see)
  tools.py     the typed, read-only tools the agent can call
  guard.py     detects text that tries to instruct the agent
  harness.py   the bounded loop: model turn -> tool calls -> ... -> one proposal
  verify.py    the deterministic gate every proposal must pass
  service.py   database side: pick cases, run, record the trace, apply accepted proposals
  adapters/    model adapters: scripted (tests) and anthropic (real)

The agent proposes. `verify.py` decides. `pipeline.py` applies. The agent has
no tool that writes anything.
"""
