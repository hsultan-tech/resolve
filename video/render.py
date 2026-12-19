"""Assemble a recorded walkthrough into the demonstration video.

    python video/render.py --capture out/capture --out out/resolve-demo.mp4
    python video/render.py --capture out/capture --stills out/stills   # one picture per shot, for review

Every picture inside the app window is a recorded frame of the running
application, chosen by timestamp. This file adds only what surrounds it: the
window, the camera, the pointer (drawn where the real one was), captions, and
the two title cards. The edit itself is in video/edit.py. Captions live in a
strip below the window, so they can never cover or imitate the interface.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import subprocess
import tempfile
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from edit import SHORTENED, Shot, build_edit

W, H, FPS = 1920, 1080, 30
WIN_X, WIN_Y, WIN_W, WIN_H = 120, 26, 1680, 945
STRIP_Y, STRIP_H = 971, 109
RADIUS = 14
CAPTION_FADE = 0.35


# ---------------------------------------------------------------- artwork --
FONT = "'Avenir Next','Segoe UI',system-ui,sans-serif"
INK, INK_2, INK_3, BRASS, GREEN = "#f0e9db", "#bcc6c0", "#909e98", "#e2ab57", "#84d3b5"
MARK = ('<svg width="92" height="92" viewBox="0 0 18 18"><path d="M3 4.5h4.2c2.4 0 3.3 4.5 6.3 4.5M3 13.5h4.2c2.4 0 '
        f'3.3-4.5 6.3-4.5" fill="none" stroke="{INK}" stroke-width="0.8" stroke-linecap="round"/>'
        f'<circle cx="14.2" cy="9" r="1.35" fill="{BRASS}"/></svg>')


def contours() -> str:
    """The application's own background lines (Story.tsx, Atmosphere)."""
    out = []
    for i in range(15):
        base, d = 40 + i * 54, ""
        for x in range(0, 1201, 40):
            y = base + math.sin(x / 190 + i * 0.62) * 34 + math.sin(x / 83 + i * 1.7) * 9 + (x / 1200) * (46 if i % 2 == 0 else -30)
            d += f"{'M' if x == 0 else 'L'}{x},{y:.1f}"
        out.append(f'<path d="{d}" vector-effect="non-scaling-stroke"/>')
    return ('<svg viewBox="0 0 1200 800" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;'
            f'fill:none;stroke:rgba(150,205,195,0.065);stroke-width:1.2">{"".join(out)}</svg>')


def caption_html(text: str, sub: str) -> str:
    small = f'<div style="font:500 19px/1.3 {FONT};color:{INK_3};margin-top:4px">{sub}</div>' if sub else ""
    return (f'<div style="position:absolute;left:{WIN_X + 4}px;top:0;height:{STRIP_H}px;display:flex;align-items:center">'
            f'<div style="width:3px;height:{58 if sub else 38}px;background:{BRASS};margin-right:20px;border-radius:2px"></div>'
            f'<div><div style="font:500 {28 if sub else 31}px/1.2 {FONT};color:{INK};letter-spacing:-0.003em;white-space:nowrap">{text}</div>{small}</div></div>')


def note_html(note: str) -> str:
    chip = (f'<span style="border:1px solid rgba(226,171,87,.5);color:{BRASS};border-radius:7px;padding:7px 13px;margin-right:20px">{note}</span>'
            if note else "")
    return (f'<div style="position:absolute;right:{WIN_X + 4}px;top:0;height:{STRIP_H}px;display:flex;align-items:center;'
            f'font:500 18px/1 {FONT};color:{INK_3};white-space:nowrap">{chip}Synthetic data</div>')


def card_html(lines: list[tuple[str, str]], part: int) -> str:
    """One layer of a title card: the layout is always complete, one part is visible."""
    rows = [f'<div style="height:104px">{MARK}</div>',
            f'<div style="font:600 64px/1 {FONT};letter-spacing:.34em;margin-right:-.34em;color:{INK}">RESOLVE</div>']
    sizes = {"lead": f"font:400 34px/1.35 {FONT};color:{INK};margin-top:34px",
             "quiet": f"font:500 20px/1.55 {FONT};color:{INK_3};margin-top:40px"}
    rows += [f'<div style="{sizes[kind]}">{text}</div>' for kind, text in lines]
    shown = "".join(f'<div style="visibility:{"visible" if max(0, i - 1) == part else "hidden"}">{row}</div>' for i, row in enumerate(rows))
    return f'<div style="position:absolute;inset:0;display:grid;place-content:center;justify-items:center;text-align:center">{shown}</div>'


POINTER = ('<svg width="30" height="38" viewBox="0 0 15 19" style="position:absolute;left:8px;top:8px;filter:drop-shadow(0 1.5px 2.5px rgba(0,0,0,.65))">'
           '<path d="M1 1v14.2l3.6-3.4 2.4 5.6 2.5-1.1-2.4-5.5h5z" fill="#fbf7ee" stroke="#101a1b" stroke-width="1.1" stroke-linejoin="round"/></svg>')


def draw_artwork(shots: list[Shot], folder: Path) -> dict:
    """Render every still layer once, with the same typeface and colours as the interface."""
    from playwright.sync_api import sync_playwright
    art: dict = {"captions": {}, "notes": {}, "cards": {}}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": W, "height": H})

        def shoot(name: str, body: str, width=W, height=H, background="transparent") -> str:
            page.set_viewport_size({"width": width, "height": height})
            page.set_content(f'<html><body style="margin:0;background:{background};-webkit-font-smoothing:antialiased;'
                             f'font-feature-settings:\'tnum\'">{body}</body></html>')
            if background == "transparent" and body:
                for box in page.evaluate("[...document.querySelectorAll('div,span')].map((e) => [e.scrollWidth, e.clientWidth, e.getBoundingClientRect().right])"):
                    if box[2] > width + 1:
                        raise SystemExit(f"caption does not fit the frame: {name}")
            path = folder / f"{name}.png"
            page.screenshot(path=str(path), omit_background=background == "transparent")
            return str(path)

        art["backdrop"] = shoot("backdrop", (
            '<div style="position:absolute;inset:0;background:radial-gradient(1200px 700px at 30% 34%,rgba(28,74,74,.42),transparent 70%),'
            'radial-gradient(900px 600px at 84% 92%,rgba(20,56,58,.4),transparent 72%),radial-gradient(700px 480px at 4% 4%,rgba(86,70,38,.14),transparent 70%),'
            f'linear-gradient(180deg,#0b1718,#071011)">{contours()}</div>'), background="#0a1415")
        art["pointer"] = shoot("pointer", POINTER, 64, 64)
        for i, shot in enumerate(shots):
            if shot.caption and (shot.caption, shot.sub) not in art["captions"]:
                art["captions"][(shot.caption, shot.sub)] = shoot(f"caption{i}", caption_html(shot.caption, shot.sub), W, STRIP_H)
            if shot.note not in art["notes"]:
                art["notes"][shot.note] = shoot(f"note{i}", note_html(shot.note), W, STRIP_H)
            if shot.card:
                art["cards"][i] = [shoot(f"card{i}_{part}", card_html(shot.card, part)) for part in range(len(shot.card) + 1)]
        # A caption and the note beside it share one line: they must not touch.
        for shot in shots:
            if shot.caption:
                left = np.asarray(Image.open(art["captions"][(shot.caption, shot.sub)]))[..., 3].any(0).nonzero()[0].max()
                right = np.asarray(Image.open(art["notes"][shot.note]))[..., 3].any(0).nonzero()[0].min()
                if left + 24 > right:
                    raise SystemExit(f"caption and note overlap: {shot.caption!r} ends at {left}, note starts at {right}")
        browser.close()
    return art


# ---------------------------------------------------------------- timeline --
def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (6 * t - 15) + 10)


def fade(now: float, start: float, end: float, length: float) -> float:
    return max(0.0, min(1.0, (now - start) / length, (end - now) / length))


class Capture:
    def __init__(self, folder: Path):
        data = json.loads((folder / "capture.json").read_text())
        self.folder = folder / "frames"
        self.view, self.marks, self.boxes = data["view"], data["marks"], data["boxes"]
        self.times = [f[0] for f in data["frames"]]
        self.names = [f[1] for f in data["frames"]]
        self.pointer = data["pointer"]
        self.pointer_times = [q[0] for q in self.pointer]

    def frame(self, t: float) -> str:
        return str(self.folder / self.names[max(0, bisect.bisect_right(self.times, t) - 1)])

    def pointer_at(self, t: float):
        """Position, and how visible it is: it fades out when it has been still for a while."""
        i = bisect.bisect_right(self.pointer_times, t)
        if not self.pointer:
            return None
        before = self.pointer[i - 1] if i else None
        after = self.pointer[i] if i < len(self.pointer) else None
        since = t - before[0] if before else 99.0
        until = after[0] - t if after else 99.0
        seen = max(0.0, min(1.0, (1.5 - since) / 0.4), min(1.0, (0.45 - until) / 0.3))
        if before and after and after[0] - before[0] < 0.2:
            k = (t - before[0]) / max(1e-6, after[0] - before[0])
            x, y = before[1] + (after[1] - before[1]) * k, before[2] + (after[2] - before[2]) * k
        else:
            x, y = (before or after)[1:3]
            if since > 1.5 and after:
                x, y = after[1:3]
        return x, y, seen

    def clicks(self, t: float):
        return [(t - q[0], q[1], q[2]) for q in self.pointer if q[3] == "click" and 0 <= t - q[0] < 1.2]


def layout(shots: list[Shot], captures: dict[str, Capture]) -> float:
    """Give every shot its place on the output clock. A dissolve overlaps two shots."""
    clock = 0.0
    for i, shot in enumerate(shots):
        if shot.source:
            capture = captures[shot.source]
            shot.src_start = capture.marks[shot.start[0]] + shot.start[1]
            if shot.end:
                span = capture.marks[shot.end[0]] + shot.end[1] - shot.src_start
                # Never slow the recording down to fill time; shorten it only when asked.
                shot.length = min(shot.length, span) if shot.length else span
                shot.speed = span / shot.length
                if shot.speed < 1.02 and shot.note == SHORTENED:
                    shot.note = ""                  # nothing was shortened: do not say so
            view = capture.view
            if shot.camera is None:
                shot.camera = [(0.0, view[0] / 2, view[1] / 2, 1.0, 0.0)]
        shot.t0 = clock - (shot.dissolve if i else 0.0)
        shot.t1 = shot.t0 + shot.length
        clock = shot.t1
    return clock


def camera_at(shot: Shot, t: float):
    keys = shot.camera
    if t <= keys[0][0]:
        return keys[0][1:]
    for a, b in zip(keys, keys[1:]):
        if t <= b[0]:
            k = ease((t - a[0]) / (b[0] - a[0]))
            return tuple(a[j] + (b[j] - a[j]) * k for j in (1, 2, 3, 4))
    return keys[-1][1:]


# ---------------------------------------------------------------- painting --
STATE: dict = {}


def setup(state: dict) -> None:
    STATE.update(state)
    art = state["art"]
    backdrop = np.asarray(Image.open(art["backdrop"]).convert("RGB")).astype(np.float32)
    # A fixed, barely visible grain keeps the dark gradients from banding in 8-bit video.
    grain = np.random.default_rng(7).normal(0, 0.9, (H, W, 1)).astype(np.float32)
    STATE["plain"] = Image.fromarray(np.clip(backdrop + grain, 0, 255).astype(np.uint8))
    big = Image.new("L", (WIN_W * 4, WIN_H * 4), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, WIN_W * 4 - 1, WIN_H * 4 - 1), RADIUS * 4, fill=255)
    STATE["mask"] = big.resize((WIN_W, WIN_H), Image.LANCZOS)
    edge = Image.new("RGBA", (WIN_W * 2, WIN_H * 2), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle((1, 1, WIN_W * 2 - 2, WIN_H * 2 - 2), RADIUS * 2, outline=(208, 226, 218, 58), width=2)
    STATE["edge"] = edge.resize((WIN_W, WIN_H), Image.LANCZOS)
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((WIN_X + 6, WIN_Y + 16, WIN_X + WIN_W - 6, WIN_Y + WIN_H + 14), RADIUS, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(22))
    STATE["stage"] = Image.composite(Image.new("RGB", (W, H), (2, 6, 7)), STATE["plain"], shadow)
    STATE["images"] = {}


def picture(path: str) -> Image.Image:
    if path not in STATE["images"]:
        STATE["images"][path] = Image.open(path).convert("RGBA")
    return STATE["images"][path]


def lay(base: Image.Image, layer: Image.Image, at: tuple[float, float], opacity: float) -> None:
    """Place a transparent layer, at a fraction of a pixel if need be."""
    if opacity <= 0.003:
        return
    x, y = math.floor(at[0]), math.floor(at[1])
    fx, fy = at[0] - x, at[1] - y
    if fx or fy:
        layer = layer.transform((layer.width + 1, layer.height + 1), Image.AFFINE, (1, 0, -fx, 0, 1, -fy), Image.BICUBIC)
    alpha = layer.getchannel("A")
    if opacity < 0.997:
        alpha = alpha.point(lambda v: round(v * opacity))
    base.paste(layer.convert("RGB"), (x, y), alpha)


def window(shot: Shot, now: float) -> Image.Image:
    """The app window at one output time: a recorded frame through the camera, plus the pointer."""
    capture: Capture = STATE["captures"][shot.source]
    local = now - shot.t0
    t = shot.src_start + local * shot.speed
    vw, vh, density = capture.view
    cx, cy, zoom, focus = camera_at(shot, local)
    cw, ch = vw / zoom, vh / zoom
    x0 = max(0.0, min(vw - cw, cx - cw / 2))
    y0 = max(0.0, min(vh - ch, cy - ch / 2))
    frame = Image.open(capture.frame(t)).convert("RGB")
    sx, sy = frame.width / vw, frame.height / vh
    image = frame.resize((WIN_W, WIN_H), Image.LANCZOS, box=(x0 * sx, y0 * sy, (x0 + cw) * sx, (y0 + ch) * sy))
    k = WIN_W / cw
    if focus > 0.01 and shot.focus:
        # A close-up dims what surrounds its subject; the subject itself is untouched.
        fx0, fy0, fx1, fy1 = shot.focus
        soft = Image.new("L", (WIN_W // 4, WIN_H // 4), 0)
        ImageDraw.Draw(soft).rounded_rectangle([v * k / 4 for v in (fx0 - x0, fy0 - y0, fx1 - x0, fy1 - y0)], 6, fill=255)
        soft = soft.filter(ImageFilter.GaussianBlur(4)).resize((WIN_W, WIN_H), Image.BICUBIC)
        image = Image.composite(image, image.point(lambda v: round(v * (1 - focus))), soft)
    if shot.speed < 1.3:
        for age, px, py in capture.clicks(t):
            if age < 0.55:
                e = 1 - (1 - age / 0.55) ** 3
                size, r = 280, (10 + 30 * e) * 2
                ring = Image.new("RGBA", (size, size), (226, 171, 87, 0))
                ImageDraw.Draw(ring).ellipse((size / 2 - r, size / 2 - r, size / 2 + r, size / 2 + r), outline=(246, 214, 150, 255), width=5)
                lay(image, ring.resize((size // 2, size // 2), Image.LANCZOS), ((px - x0) * k - size / 4, (py - y0) * k - size / 4), 0.85 * (1 - e))
        at = capture.pointer_at(t)
        if at and at[2] > 0:
            # The sprite's tip sits at (10, 10) in its 64px picture.
            lay(image, picture(STATE["art"]["pointer"]), ((at[0] - x0) * k - 10, (at[1] - y0) * k - 10), at[2])
    lay(image, STATE["edge"], (0, 0), 1.0)
    return image


def base_of(shot: Shot, index: int, now: float) -> Image.Image:
    if shot.card:
        canvas = STATE["plain"].copy()
        for part, path in enumerate(STATE["art"]["cards"][index]):
            t = now - shot.t0 - shot.lead_in - part * 0.45
            shown = ease(t / 0.8)
            lay(canvas, picture(path), (0, round((1 - shown) * 12, 2)), shown)
        return canvas
    canvas = STATE["stage"].copy()
    canvas.paste(window(shot, now), (WIN_X, WIN_Y), STATE["mask"])
    return canvas


def paint(index: int) -> bytes:
    now = index / FPS
    shots: list[Shot] = STATE["shots"]
    active = [(i, s) for i, s in enumerate(shots) if s.t0 <= now < s.t1] or [(len(shots) - 1, shots[-1])]
    i, shot = active[0]
    canvas = base_of(shot, i, now)
    if len(active) > 1:
        j, incoming = active[1]
        k = ease((now - incoming.t0) / (shot.t1 - incoming.t0))
        canvas = Image.blend(canvas, base_of(incoming, j, now), k)
    for text, start, end in STATE["caption_track"]:
        if start <= now < end:
            lay(canvas, picture(STATE["art"]["captions"][text]), (0, STRIP_Y), fade(now, start, end, CAPTION_FADE))
    for note, start, end in STATE["note_track"]:
        if start <= now < end:
            lay(canvas, picture(STATE["art"]["notes"][note]), (0, STRIP_Y), fade(now, start, end, CAPTION_FADE))
    out = STATE["fade_out"]
    if now > out:
        canvas = ImageChops.multiply(canvas, Image.new("RGB", canvas.size, (round(255 * max(0.0, 1 - (now - out) / 0.6)),) * 3))
    return canvas.tobytes()


def track(shots: list[Shot], value) -> list:
    """Join neighbouring shots that carry the same words, so a caption holds through a cut."""
    out: list = []
    for shot in shots:
        v = value(shot)
        if v is None:
            continue
        if out and out[-1][0] == v and abs(out[-1][2] - shot.t0) < 1.0:
            out[-1][2] = shot.t1
        else:
            if out and out[-1][2] > shot.t0:      # a dissolve: the old words leave first
                middle = (out[-1][2] + shot.t0) / 2
                out[-1][2] = middle
                out.append([v, middle, shot.t1])
            else:
                out.append([v, shot.t0, shot.t1])
    return [tuple(x) for x in out]


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble a recorded walkthrough into a video")
    parser.add_argument("--capture", required=True, type=Path)
    parser.add_argument("--out", type=Path, help="the MP4 to write")
    parser.add_argument("--stills", type=Path, help="write review pictures instead of a video")
    parser.add_argument("--every", type=float, help="with --stills: one picture every N seconds")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    captures = {name: Capture(args.capture / name) for name in ("story", "console")}
    session = json.loads((args.capture / "session.json").read_text())
    shots = build_edit(captures, session)
    total = layout(shots, captures)
    frames = round(total * FPS)
    print(f"{len(shots)} shots, {total:.2f} s, {frames} frames")
    for i, s in enumerate(shots):
        print(f"  {i:2d} {s.t0:6.2f}-{s.t1:6.2f}  {s.source or 'card':8s} x{s.speed:4.2f}  {s.caption or ''}")

    with tempfile.TemporaryDirectory() as tmp:
        state = {"shots": shots, "captures": captures, "art": draw_artwork(shots, Path(tmp)),
                 "caption_track": track(shots, lambda s: (s.caption, s.sub) if s.caption else None),
                 "note_track": track(shots, lambda s: None if s.card else s.note), "fade_out": total - 0.6}
        if args.stills:
            args.stills.mkdir(parents=True, exist_ok=True)
            setup(state)
            times = ([k * args.every for k in range(int(total / args.every) + 1)] if args.every
                     else [s.t0 + (s.t1 - s.t0) * 0.62 for s in shots])
            for t in times:
                index = min(frames - 1, round(t * FPS))
                Image.frombytes("RGB", (W, H), paint(index)).save(args.stills / f"t{index / FPS:06.2f}.jpg", quality=88)
            print(f"{len(times)} pictures in {args.stills}")
            return
        args.out.parent.mkdir(parents=True, exist_ok=True)
        encoder = subprocess.Popen([
            "ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "15",
            "-level", "4.1", "-refs", "4",      # plays on ordinary hardware decoders
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart",
            "-metadata", "title=Resolve product demonstration", str(args.out)], stdin=subprocess.PIPE)
        with Pool(args.workers, setup, (state,)) as pool:
            for done, data in enumerate(pool.imap(paint, range(frames), chunksize=4), 1):
                encoder.stdin.write(data)
                if done % 300 == 0:
                    print(f"  {done}/{frames}", flush=True)
        encoder.stdin.close()
        if encoder.wait():
            raise SystemExit("ffmpeg failed")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
