"""The edit: which moments of the recording are shown, for how long, and the words beside them.

Moments are named marks written by video/capture.py, so the same edit fits any
recording. Numbers quoted in captions are read from the saved measurements or
from the recorded session, never typed in.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MEASURED = Path(__file__).resolve().parent.parent / "frontend" / "public" / "measured.json"
SHORTENED = "Waiting time shortened"


@dataclass
class Shot:
    source: str | None = None                    # "story", "console", or None for a title card
    start: tuple[str, float] = ("", 0.0)         # (mark, seconds after it)
    end: tuple[str, float] | None = None
    length: float = 0.0                          # seconds on screen; shorter than the recording = shortened
    camera: list | None = None                   # [(seconds into the shot, centre x, centre y, zoom, dimming)]
    focus: tuple | None = None                   # the subject of a close-up: (left, top, right, bottom), css pixels
    caption: str = ""
    sub: str = ""
    note: str = ""
    dissolve: float = 0.0                        # seconds of overlap with the shot before
    card: list | None = None
    lead_in: float = 0.3
    # filled in by render.layout
    t0: float = field(default=0.0, init=False)
    t1: float = field(default=0.0, init=False)
    src_start: float = field(default=0.0, init=False)
    speed: float = field(default=1.0, init=False)


def benchmark() -> tuple[str, str]:
    """The one model evaluation, with the engine it was measured on."""
    for group in json.loads(MEASURED.read_text())["sets"]:
        rows = {row["arm"]: row for row in group["rows"]}
        if rows.get("live", {}).get("kind") == "model":
            rules, model = rows["baseline-at-live-run"], rows["live"]
            commit = model["label"].split("commit ")[1].rstrip(")")
            assert commit in rules["label"] and model["false_merge_pairs"] == 0
            return (f"Matching record pairs found: {rules['recall']:.0%} by rules alone, {model['recall']:.0%} with the model. No false merges.",
                    f"One model run on {group['cases']} synthetic cases, measured on an earlier engine (commit {commit}), not the current one.")
    raise SystemExit("measured.json holds no model evaluation")


def build_edit(captures: dict, session: dict) -> list[Shot]:
    first, second = session["runs"]
    assert first["outcome"] == "abstained" and second["outcome"] == "applied"
    checks = second["validation"]["checks"]
    passed = sum(c["passed"] for c in checks)
    # Framings of the guided view (1280x720): the whole window, and close-ups
    # whose edges fall between elements, never through a word.
    wide = (640, 360, 1.0, 0.0)
    canvas = (491, 381, 1.6, 0.0)
    upper, lower, profile = (923, 262, 1.79, 0.62), (923, 519, 1.79, 0.62), (853, 368, 1.5, 0.62)
    panel = (927, 63, 1269, 709)
    boxes = {**captures["story"].boxes, **captures["console"].boxes}

    def around(name: str, pad: float = 7) -> tuple:
        b = boxes[name]
        return (b["x"] - pad, b["y"] - pad, b["x"] + b["width"] + pad, b["y"] + b["height"] + pad)
    whole = (800, 450, 1.0, 0.0)
    result, attribution = benchmark()
    recorded = session["recorded_at"][:10]
    return [
        Shot(card=[("lead", "Which records describe the same business?")], length=3.6, lead_in=0.1),
        Shot("story", ("open", 0.3), end=("open", 5.6), dissolve=0.7, caption="Six records. One business name. Two addresses.",
             camera=[(0, *wide), (1.7, *wide), (3.5, *canvas)]),
        Shot("story", ("open", 5.6), end=("ask1", 0.6), caption="Is this one business or two? The name alone cannot say.",
             focus=around("panel"), camera=[(0, *canvas), (0.6, *canvas), (2.2, *upper)]),
        Shot("story", ("ask1", 0.0), end=("run1_started", 0.5), caption="Resolve asks a live model to investigate.",
             dissolve=0.6, camera=[(0, *wide)]),
        Shot("story", ("run1_started", 0.5), end=("run1_shown", 0.0), length=9.5, note=SHORTENED,
             caption="It reads the source records and compares what they say.", camera=[(0, *wide)]),
        Shot("story", ("run1_shown", 0.0), end=("run1_shown", 5.4), caption="Not enough evidence. Nothing is merged.", camera=[(0, *wide)]),
        Shot("story", ("filing", 0.0), end=("filing_added", 1.0), caption="Then a new registry filing arrives.", camera=[(0, *wide)]),
        Shot("story", ("filing_added", 1.0), end=("filing_added", 8.4), caption="It names the old address beside the new one.",
             focus=panel, camera=[(0, *wide), (1.7, *upper)]),
        Shot("story", ("ask2", -0.2), end=("run2_started", 0.5), caption="With new evidence, the question is asked again.",
             dissolve=0.6, camera=[(0, *wide)]),
        Shot("story", ("run2_started", 0.5), end=("run2:Proposed: same business", 0.0), length=9.0, note=SHORTENED,
             caption="The model reads the filing and quotes it.", camera=[(0, *wide)]),
        Shot("story", ("run2:Proposed: same business", 0.0), end=("run2:Verifying · 1 of 5", 0.0),
             caption="The model proposes a match. Fixed rules, not the model, decide.", focus=panel, camera=[(0, *wide), (1.2, *lower)]),
        Shot("story", ("run2:Verifying · 1 of 5", 0.0), end=("run2:Accepted", 0.1),
             caption="The model proposes a match. Fixed rules, not the model, decide.", focus=panel, camera=[(0, *lower)]),
        Shot("story", ("run2:Accepted", 0.1), end=("resolved", 4.0),
             caption=f"{passed} of {len(checks)} checks passed. Two identities become one.",
             focus=panel, camera=[(0, *lower), (0.95, *wide)]),
        Shot("story", ("resolved", 4.0), end=("sources", 4.6), caption="One verified profile, with its history and sources.",
             focus=panel, camera=[(0, *wide), (1.5, *profile)]),
        Shot("console", ("workspace", 0.2), end=("workspace", 4.6), dissolve=0.5, caption="Every step is stored and can be inspected.",
             camera=[(0, *whole)]),
        Shot("console", ("trace", 0.1), end=("trace", 5.7), dissolve=0.4, caption="Each tool call, quotation and check, with its cost.",
             camera=[(0, 800, 450, 1.28, 0.0)]),
        Shot("console", ("measured", 0.2), end=("measured", 6.8), dissolve=0.4, caption=result, sub=attribution,
             focus=around("benchmark"), camera=[(0, 800, 490, 1.23, 0.0), (0.6, 800, 490, 1.23, 0.0), (1.6, 800, 490, 1.23, 0.55)]),
        Shot(card=[("lead", "Evidence-backed business intelligence."),
                   ("quiet", f"Recorded from the running application with a live model ({second['model'] or 'SCRIPTED, not AI'}), {recorded}.<br>"
                             "Waiting time shortened. All data is synthetic.")],
             length=5.6, dissolve=0.7, lead_in=0.5),
    ]
