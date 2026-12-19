# The demonstration video

Three scripts turn one walkthrough of the running application into
`out/resolve-demo.mp4` (1920×1080, 30 fps, silent). `out/` is not in Git.

| file | role |
|---|---|
| `capture.py` | drives the real interface with a real pointer and saves what the browser painted, the pointer path and named moments |
| `edit.py` | the edit: which moments are shown, for how long, and the captions |
| `render.py` | the window, camera, pointer, captions and title cards; encodes with FFmpeg |

## What is real, and what is added

Every picture inside the app window is a recorded frame, chosen by timestamp.
Around it, `render.py` adds the window frame, the camera moves, the dimming in
close-ups, captions, and a pointer drawn where the real one was. No response is
replaced and no outcome is written into the edit: it refuses to build if the
first run did not abstain or the second was not applied.

Time is shortened only while the model is working, and those shots say "Waiting
time shortened". The benchmark caption is read from
`frontend/public/measured.json` and names its engine.

## Rehearse (no model, no cost)

Start the rehearsal API and interface (see the main `README.md`), then:

```bash
alias vpy='uv run --no-project --python 3.12 --with playwright==1.48.0 --with pillow --with numpy python'
vpy -m playwright install chromium      # once
vpy video/capture.py --ui http://localhost:5190 --out out/rehearsal --expect scripted
vpy video/render.py  --capture out/rehearsal --stills out/stills     # one picture per shot
```

Footage from a rehearsal carries the "SCRIPTED — not AI" label on screen.

## Record (two paid model calls)

```bash
vpy video/capture.py --ui http://localhost:5190 --out out/capture --expect live --confirm-live
vpy video/render.py  --capture out/capture --out out/resolve-demo.mp4
```

`capture.py` starts nothing on a live server without `--confirm-live`, refuses a
budget above $1 or a database that already holds investigations, and stops
without a retry if an outcome is not the expected one. The console shots only
read, so `--only console` can repeat them for free.

The delivered video was recorded on 2026-12-19. Its two runs are stored in
`evaluation/results/demo_video_2026-12-19_1830.json`.
