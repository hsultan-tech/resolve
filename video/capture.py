"""Record one walkthrough of the running application.

    python video/capture.py --ui http://localhost:5195 --out out/rehearsal --expect scripted
    python video/capture.py --ui http://localhost:5191 --out out/capture --expect live --confirm-live
    python video/capture.py --ui ... --out ... --expect live --only console    # GET requests only

It drives the real interface with a real pointer and saves what the browser
painted: numbered JPEG frames with timestamps, the pointer path, and named
marks ("run1_started", "resolved", ...) that video/render.py edits against.
It never answers a request itself and it never retries an investigation.

A live walkthrough makes exactly two paid model calls, so the script refuses
to start unless --confirm-live is given, the server reports a real model, the
budget is at most $1, and no investigation has been stored yet. If a run ends
in anything but the expected outcome it stops there, keeps the footage and
says what happened.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import sys
import time
import urllib.request
from pathlib import Path

from playwright.async_api import Error as BrowserError, async_playwright

STORY_VIEW = (1280, 720, 2.25)      # css width, css height, pixel density: 2880x1620
CONSOLE_VIEW = (1600, 900, 1.8)     # the console needs more room: also 2880x1620
RUN_TIMEOUT_S = 240
MAX_BUDGET_USD = 1.0


class Unexpected(Exception):
    """The application did something the walkthrough does not expect. Stop, do not retry."""


def get(ui: str, path: str):
    with urllib.request.urlopen(f"{ui}/api{path}", timeout=15) as response:
        return json.load(response)


class Recorder:
    """Frames, pointer positions and marks of one browser page, on one clock."""

    def __init__(self, page, folder: Path, view):
        self.page, self.folder, self.view = page, folder, view
        self.frames: list[tuple[float, str]] = []
        self.pointer: list[tuple[float, float, float, str]] = []
        self.marks: dict[str, float] = {}
        self.boxes: dict[str, dict] = {}
        self.x, self.y = view[0] * 0.56, view[1] * 0.97
        self.recording = False

    async def start(self):
        (self.folder / "frames").mkdir(parents=True, exist_ok=True)
        self.cdp = await self.page.context.new_cdp_session(self.page)
        self.cdp.on("Page.screencastFrame", lambda e: asyncio.ensure_future(self._on_frame(e)))
        self.recording = True
        await self.page.mouse.move(self.x, self.y)
        await self.cdp.send("Page.startScreencast", {
            "format": "jpeg", "quality": 90, "everyNthFrame": 1,
            "maxWidth": round(self.view[0] * self.view[2]), "maxHeight": round(self.view[1] * self.view[2])})

    async def _on_frame(self, event):
        if not self.recording:
            return
        name = f"{len(self.frames):06d}.jpg"
        self.frames.append((event["metadata"]["timestamp"], name))
        (self.folder / "frames" / name).write_bytes(base64.b64decode(event["data"]))
        try:
            await self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        except Exception:  # the page closed while the last frame was in flight
            pass

    async def stop(self):
        await self.page.wait_for_timeout(400)
        self.recording = False
        await self.cdp.send("Page.stopScreencast")

    def mark(self, name: str):
        self.marks[name] = time.time()
        print(f"  {name}", flush=True)

    async def box(self, name: str, selector: str):
        """Remember where something is on the page (css pixels), for the camera."""
        found = await self.page.locator(selector).first.bounding_box()
        if found:
            self.boxes[name] = found

    async def glide(self, x: float, y: float, seconds: float = 0.9):
        """Move the real pointer along a slightly curved, eased path."""
        x0, y0, start = self.x, self.y, time.time()
        dx, dy = x - x0, y - y0
        bow = min(26.0, math.hypot(dx, dy) * 0.06)
        length = math.hypot(dx, dy) or 1.0
        while True:
            t = min(1.0, (time.time() - start) / seconds)
            e = t * t * t * (t * (6 * t - 15) + 10)
            off = math.sin(math.pi * e) * bow
            self.x, self.y = x0 + dx * e - dy / length * off, y0 + dy * e + dx / length * off
            await self.page.mouse.move(self.x, self.y)
            self.pointer.append((time.time(), self.x, self.y, "move"))
            if t >= 1.0:
                return
            await asyncio.sleep(1 / 90)

    async def click(self, selector: str, seconds: float = 0.9, settle: float = 0.35, aim=(0.5, 0.55)):
        target = self.page.locator(selector).first
        await target.wait_for(state="visible", timeout=10_000)
        b = await target.bounding_box()
        await self.glide(b["x"] + b["width"] * aim[0], b["y"] + b["height"] * aim[1], seconds)
        await asyncio.sleep(settle)
        self.pointer.append((time.time(), self.x, self.y, "click"))
        await self.page.mouse.down()
        await asyncio.sleep(0.07)
        await self.page.mouse.up()

    def save(self, extra: dict):
        (self.folder / "capture.json").write_text(json.dumps({
            "view": self.view, "frames": self.frames, "pointer": self.pointer,
            "marks": self.marks, "boxes": self.boxes, **extra}, indent=1))


async def open_page(p, view, url):
    w, h, density = view
    # A forced scale factor, not an emulated one: an emulated viewport is
    # recorded at 1x. Playwright's own Chromium has no window frame, so the
    # window size is the viewport size.
    browser = await p.chromium.launch(headless=True, args=[
        f"--force-device-scale-factor={density}", f"--window-size={w},{h}"])
    context = await browser.new_context(no_viewport=True)
    page = await context.new_page()
    await page.goto(url)
    inner = await page.evaluate("[innerWidth, innerHeight]")
    if inner != [w, h]:
        raise Unexpected(f"viewport is {inner}, wanted {[w, h]}")
    return browser, page


def check_start(ui: str, expect: str, confirmed: bool) -> dict:
    availability = get(ui, "/investigations/availability")
    budget = availability["budget"]
    if not availability["available"]:
        raise SystemExit(f"not starting: {availability['reason']}")
    if (expect == "live") == availability["scripted"]:
        raise SystemExit(f"not starting: expected a {expect} server, found adapter {availability['adapter']}")
    if expect == "live":
        if not confirmed:
            raise SystemExit("not starting: a live walkthrough makes two paid model calls; add --confirm-live")
        if budget["limit_usd"] > MAX_BUDGET_USD:
            raise SystemExit(f"not starting: the server's budget is ${budget['limit_usd']}, more than ${MAX_BUDGET_USD}")
    if get(ui, "/investigations"):
        raise SystemExit("not starting: this database already holds investigations; a walkthrough is recorded once")
    return availability


async def follow_run(rec: Recorder, ui: str, name: str, number: int, wanted: str) -> dict:
    """Wait for the interface to finish showing the run, then compare with the API."""
    await rec.page.wait_for_selector(".st-stage.ph-running", timeout=20_000)
    aside = asyncio.ensure_future(rec.glide(700, 694, 1.0))      # leave the canvas free
    seen: set[str] = set()
    deadline = time.time() + RUN_TIMEOUT_S
    while time.time() < deadline:
        state = await rec.page.evaluate("""() => ({
            phase: document.querySelector('.st-stage')?.className ?? '',
            bond: document.querySelector('.cv-bond-label')?.textContent ?? '',
            proposal: !!document.querySelector('.pn-proposal'),
            checks: document.querySelectorAll('.pn-verify .pn-checks li').length })""")
        if state["bond"] and state["bond"] not in seen and "ph-running" in state["phase"]:
            seen.add(state["bond"])
            rec.mark(f"{name}:{state['bond']}")
        if "ph-running" not in state["phase"] and "ph-loading" not in state["phase"]:
            break
        await asyncio.sleep(0.04)
    rec.mark(f"{name}_shown")
    await aside
    runs = sorted(get(ui, "/investigations"), key=lambda r: r["id"])
    if len(runs) != number:
        raise Unexpected(f"{len(runs)} investigations are stored after {name}, wanted {number}")
    run = runs[-1]
    print(f"  {name}: {run['status']} / {run['outcome']}  model={run['model']} scripted={run['scripted']} "
          f"cost=${run.get('estimated_cost_usd')} latency={run.get('latency_ms')} ms", flush=True)
    if run["outcome"] != wanted:
        raise Unexpected(f"{name} ended as {run['status']}/{run['outcome']}, the walkthrough expects {wanted}")
    return run


async def ask(rec: Recorder, button: str, number: int, live: bool):
    """Press Investigate. With a real model the interface asks for a second, explicit
    confirmation of the cost; a scripted stand-in starts at the first click."""
    rec.mark(f"ask{number}")
    await rec.click(button, 1.2)
    if live:
        await rec.page.wait_for_selector(".st-dock.stacked", timeout=10_000)
        rec.mark(f"confirm{number}")
        await rec.page.wait_for_timeout(1300)
        await rec.click('.st-dock.stacked .st-go:has-text("Confirm")', 0.6)
    rec.mark(f"run{number}_started")


async def story(p, ui: str, out: Path, live: bool) -> dict:
    browser, page = await open_page(p, STORY_VIEW, f"{ui}/#/story")
    rec = Recorder(page, out / "story", STORY_VIEW)
    result: dict = {"runs": [], "stopped": None}
    try:
        await page.wait_for_selector(".st-stage.ph-fragmented .cv-bond-label", timeout=15_000)
        await page.wait_for_timeout(1500)
        await rec.box("panel", ".st-panel")
        await rec.box("dock", ".st-dock")
        await rec.start()
        rec.mark("open")
        await page.wait_for_timeout(9000)

        await ask(rec, '.st-go:has-text("Investigate")', 1, live)
        result["runs"].append(await follow_run(rec, ui, "run1", 1, "abstained"))
        await rec.box("panel_abstained", ".st-panel")
        await page.wait_for_timeout(7000)

        rec.mark("filing")
        await rec.click('.st-go:has-text("Add the filing")', 1.1)
        await page.wait_for_selector(".st-stage.ph-evidence .pn-sheet", timeout=20_000)
        rec.mark("filing_added")
        await page.wait_for_timeout(1400)
        await rec.box("sheet", ".pn-sheet")
        await rec.box("mention", ".pn-sheet .mk-mention")
        mention = rec.boxes["mention"]
        await page.wait_for_timeout(1200)
        await rec.glide(mention["x"] + mention["width"] * 0.8, mention["y"] + mention["height"] + 5, 1.2)
        await page.wait_for_timeout(5600)

        await ask(rec, '.st-go:has-text("Investigate again")', 2, live)
        result["runs"].append(await follow_run(rec, ui, "run2", 2, "applied"))
        await page.wait_for_selector(".pn-resolution", timeout=20_000)
        rec.mark("resolved")
        await page.wait_for_timeout(1200)
        await rec.box("before", ".pn-before")
        await rec.box("after", ".pn-after")
        await page.wait_for_timeout(6000)
        rec.mark("sources")
        await slow_scroll(page, ".st-panel-scroll", 2000, 2.2)
        await page.wait_for_timeout(4500)
        rec.mark("end")
    except (Unexpected, BrowserError) as problem:
        result["stopped"] = str(problem).splitlines()[0]
        await page.wait_for_timeout(3000)
    finally:
        await rec.stop()
        rec.save(result)
        await browser.close()
    return result


async def slow_scroll(page, selector: str, distance: float, seconds: float):
    """Scroll one element at an even, eased pace; the browser paints every step."""
    await page.evaluate("""([selector, distance, ms]) => new Promise((done) => {
        const el = document.querySelector(selector), from = el.scrollTop, t0 = performance.now();
        const step = (now) => {
          const t = Math.min(1, (now - t0) / ms), e = t < 0.5 ? 2 * t * t : 1 - (2 - 2 * t) ** 2 / 2;
          el.scrollTop = from + Math.min(distance, el.scrollHeight - el.clientHeight - from) * e;
          t < 1 ? requestAnimationFrame(step) : done();
        };
        requestAnimationFrame(step); })""", [selector, distance, seconds * 1000])


async def console(p, ui: str, out: Path) -> None:
    """The engineering console over the same stored state. Reads only."""
    latest = max(r["id"] for r in get(ui, "/investigations"))
    browser, page = await open_page(p, CONSOLE_VIEW, f"{ui}/#/workspace")
    rec = Recorder(page, out / "console", CONSOLE_VIEW)
    rec.x, rec.y = 900, 860
    try:
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(1500)
        await rec.start()
        rec.mark("workspace")
        await rec.glide(760, 700, 1.4)
        await page.wait_for_timeout(5500)

        await page.goto(f"{ui}/#/investigations/{latest}")
        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(900)
        rec.mark("trace")
        await page.wait_for_timeout(1200)
        await slow_scroll(page, "main.page", 900, 4.2)
        await page.wait_for_timeout(1200)

        await page.goto(f"{ui}/#/measured")
        await page.wait_for_selector("text=Deterministic vs live hybrid")
        await page.evaluate("""() => {
            const head = [...document.querySelectorAll('h2, h3, h4, b, strong, span, p')]
              .find((e) => e.textContent.trim() === 'Deterministic vs live hybrid');
            const page = document.querySelector('main.page');
            let card = head;
            while (card.getBoundingClientRect().height < 250) card = card.parentElement;
            card.id = 'video-benchmark';          // a handle for the camera; nothing visible changes
            page.scrollTop += head.getBoundingClientRect().top - 150; }""")
        await page.wait_for_timeout(900)
        await rec.box("benchmark", "#video-benchmark")
        rec.mark("measured")
        await page.wait_for_timeout(8000)
        rec.mark("end")
    finally:
        await rec.stop()
        rec.save({"investigation": latest})
        await browser.close()


async def main() -> int:
    parser = argparse.ArgumentParser(description="Record one walkthrough of the running application")
    parser.add_argument("--ui", required=True, help="address of the running interface")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--expect", choices=["live", "scripted"], required=True)
    parser.add_argument("--confirm-live", action="store_true", help="two paid model calls will be made")
    parser.add_argument("--only", choices=["story", "console"])
    args = parser.parse_args()

    async with async_playwright() as p:
        if args.only != "console":
            if (args.out / "story" / "capture.json").exists():
                raise SystemExit(f"not starting: {args.out}/story already holds a capture")
            before = check_start(args.ui, args.expect, args.confirm_live)
            print(f"recording: adapter {before['adapter']}, model {before['model']}", flush=True)
            result = await story(p, args.ui, args.out, args.expect == "live")
            (args.out / "session.json").write_text(json.dumps(
                {"expect": args.expect, "availability": before, "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "usage": get(args.ui, "/investigations/usage"), **result}, indent=1))
            if result["stopped"]:
                print(f"STOPPED: {result['stopped']}. Nothing was retried.", file=sys.stderr)
                return 2
        if args.only != "story":
            await console(p, args.ui, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
