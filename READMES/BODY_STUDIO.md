# Body Studio and semantic poses (Step 17)

The Studio is a local test bench for the VRM body. It edits the same semantic
pose format the renderer will accept from the director/LLM, against the real
MIMI2 rig. No network service is involved and no LLM is wired yet.

## Run it

```powershell
.\.venv\Scripts\python.exe tools\studio.py
```

or use **Open Studio** in the VRM tray menu. The server binds to
`127.0.0.1` on a free port; the page is
`http://127.0.0.1:<port>/web/studio/index.html`. Pass `--photo-booth` to
`tools\studio.py` (or use **Open Photo Booth** in the tray or **Open Photo
Booth** in the control panel's Studio tab) to open straight into Photo Booth
mode, `?mode=photo-booth`. The control panel's Studio tab also has **Open
Studio** for the editor mode.

## What is in the box

| Path | Purpose |
|---|---|
| `config/body_spec.json` | Semantic controls, ranges, measured signs, bone weights, descriptions, head/arm limits. |
| `config/vrm_hand_poses.json` | Step 16e measured finger curls. |
| `src/avatar/body_spec.py` | Validation, clamping, hand expansion, rest composition, timeline sampling, speed limiting, collision checks, prompt export. |
| `web/studio/pose_engine.js` | Browser/Node numeric twin of the Python engine. |
| `web/studio/` | The Studio page, UI and CSS. |
| `assets/poses/*.json` | Starter poses and timelines. |
| `src/avatar/studio_server.py` | Stdlib HTTP server and `/api` endpoints. |
| `tools/studio.py` | CLI launcher. |

Three.js, three-vrm, `OrbitControls` and `TransformControls` are vendored under
`web/vendor/`; the Studio never loads a CDN URL.

## Screenshots

| Think pose | Wave timeline | Body Spec export |
|---|---|---|
| ![Think pose](step17_views/studio_think.png) | ![Wave timeline](step17_views/studio_wave_timeline.png) | ![Body Spec export](step17_views/studio_body_spec.png) |


## Pose format

```json
{
  "version": 1,
  "name": "Think",
  "tags": ["think", "pensive"],
  "description": "Head tilted, eyes up, right hand lifted toward the chin.",
  "when_to_use": "Use while considering a question.",
  "joints": {
    "head.roll": -9,
    "head.yaw": -6,
    "rightArm.raise": 34,
    "rightArm.forward": 54,
    "rightForearm.bend": 108
  },
  "hands": {"left": "relaxed", "right": "relaxed"},
  "expressions": {"relaxed": 0.25},
  "gaze": {"yaw": -0.15, "pitch": 0.25}
}
```

`joints` values are **degrees relative to the rest pose**, not raw bone Euler
angles. Keys are `part.control`, e.g. `head.yaw`, `leftArm.raise`,
`rightForearm.bend`, `hips.shift`.

`hands` accepts a named 16e pose (`relaxed`, `open`, `fist`, `point`, `peace`,
`thumbs_up`, `ok`, `three`) or a per-finger curl map with
`Thumb/Index/Middle/Ring/Little` in `0..1`.

`expressions` are capability-filtered VRM expression weights in `0..1`; unknown
names on the current model are dropped with a warning. `gaze` is normalized
`-1..1`, applied as +/-30 degrees.

### Sign conventions

These were measured on MIMI2 and are shared with the Studio:

- Head: `+yaw` turns to her left, `+pitch` lifts the chin, `+roll` tilts toward
  her left shoulder.
- Chest/spine: `+lean` is forward, `+twist` turns left, `+bend` bends left.
- Shoulders/arms: `raise` lifts the arm on both sides, `forward` swings forward
  on both sides, `twist` rotates about the bone.
- Forearms: `bend` closes the elbow on both sides.
- Hips: `+shift` moves weight to her left, `+turn` turns left, `+lean` tips
  forward.

The spec stores the actual per-bone axis/sign/weight mapping, so both engines
expand the same semantic values rather than duplicating formulas.

## Timeline format

```json
{
  "version": 1,
  "name": "Wave hello",
  "duration": 2.4,
  "keys": [
    {"t": 0.0, "ease": "ease_out", "pose": {"joints": {"rightArm.raise": 58}}},
    {"t": 0.45, "ease": "smooth", "pose": {"joints": {"rightArm.raise": 96}}},
    {"t": 2.4, "ease": "ease_in", "pose": {"joints": {"rightArm.raise": 10}}}
  ]
}
```

`ease` names: `linear`, `smooth`, `ease_in`, `ease_out`, `step`. The **end
key's** ease drives the segment, matching the JS twin. Hands are interpolated as
curls, so `open -> fist` blends finger-by-finger rather than snapping.

The player rate-limits one sampled step to `max_speed_deg_s` (default 540) and
fades in/out over 250 ms. It composes on top of rest pose, VRMA clips, intents
and the hand-pose layer; clipping is still governed by the 16c head and 16e arm
limits.

## Collision guard

After composing, the Studio and the player can compare world positions of
`UpperArm/LowerArm/Hand/*Distal` bones against `head`/`neck` (50 mm) and
`chest`/`upperChest`/`hips` (40 mm). The Studio shows a badge; `body_spec.py`
returns structured violations for tests and future director blocking. It is
advisory in the Studio so an author can see and fix a bad pose.

## Studio controls

- Drop a `.vrm` (validated by the local server) or **Load MIMI2**.
- Orbit with left drag, pan with right drag, zoom with the wheel.
- Body sliders are grouped by part; click a part name to attach the rotate gizmo
  to its normalized bone. **Mirror L/R** copies semantic values to the opposite
  side where a counterpart exists.
- Click a bone in the viewport to select it. The gizmo writes back into the
  matching spec control and clamps to that control's range.
- Hands, expressions and gaze have dedicated controls.
- Timeline: scrub, play/pause (Space), add a key at the playhead, drag key
  markers, delete, choose ease and duration.
- **Save pose** / **Save timeline** write JSON into `assets/poses/` through the
  server; **Load JSON** reads a local file. The library list loads/plays the
  starter documents.
- **Export Body Spec** shows the compact prompt text; **Screenshot** downloads a
  PNG; the colour picker changes the background; Undo/Redo cover pose and
  timeline edits.

## Photo Booth mode (Step 22)

Photo Booth is a simplified viewer mode inside the same Studio window, server
and renderer. Switch with the topbar **Studio** / **Photo Booth** toggle, launch
directly with `tools\studio.py --photo-booth`, or use **Open Photo Booth** in the
tray menu. It shares the MIMI2 / `Open .vrm` upload pipeline, so no second model
loader or server is needed.

- **Pose & gestures** plays the 12 starter gesture timelines and the five VRMA
  clips (`idle_a`, `idle_b`, `nod`, `shake`, `tilt`) through the shared Mixer.
  Clicking the active item or **Stop** returns to rest.
- **Mood** lists the 11 presets from `config/vrm_moods.json`. Selecting a mood
  posts to `/api/photo_booth/mood`; the server reuses the main viewer's
  `load_vrm_moods` + `face_safe_weights` + `VrmMap.intents_to_pose` path, and the
  browser applies the returned face-safe expression weights and bone offsets as
  an eased additive overlay on top of the current pose/timeline. It does not
  introduce a second mood mapping.
- **Camera** has Full body, Upper body, Face, Hands and Reset view presets with
  a short tween, plus free left-drag orbit, Shift/right/middle-drag pan, wheel
  zoom and double-click reset. Presets and mouse math share
  `web/vrm/view_math.js` with the main viewer.
- **Background** reuses the topbar `#bg-color` picker, adds three solid swatches
  and accepts a local image (validated as `image/*`). An uploaded image is a CSS
  backdrop behind the transparent Photo Booth canvas; PNG capture cover-fits it
  into the offscreen canvas before drawing the WebGL frame.
- **Capture** takes PNGs cropped centrally on an offscreen canvas for Square
  (1:1), Portrait (3:4) or Widescreen (16:9), without resizing the live viewport.
  Video uses `canvas.captureStream(30)` + `MediaRecorder` WebM (VP9/VP8 fallback)
  at 6 Mbps, shows a visible `REC 0:0x / 0:15` indicator with a Stop button and
  **hard-stops at 15 seconds**. If `captureStream` or `MediaRecorder`/WebM is
  unavailable, the video button is disabled up front with the reason in its
  tooltip and status line. The WebM and PNG downloads happen client-side.
  Uploaded-image backgrounds are composited into PNGs only, not into WebM
  video; solid backgrounds are in-canvas and therefore recorded.
- Leaving Photo Booth restores the Studio snapshot (pose, timeline, playhead,
  playing/paused state, selected bone, expression/mood layers, background and
  camera/orbit state). Loading a model while in Photo Booth invalidates that
  snapshot and resets to the neutral rest state.

## API (local only)

| Endpoint | Method | Notes |
|---|---|---|
| `/api/health` | GET | Liveness. |
| `/api/body_spec` | GET | Spec, hand library, prompt and rest pose (degrees). |
| `/api/poses` | GET | Library metadata. |
| `/api/poses/<file>.json` | GET | One document. |
| `/api/poses` | POST | Validate and save `{filename, document}`. |
| `/api/validate` | POST | Raw `.vrm` with `X-Filename`; runs `validate_vrm`, returns a token URL. |
| `/api/model/<token>` | GET | Streams the validated bytes from a temp directory. |
| `/api/photo_booth` | GET | Photo Booth catalog: 12 gesture timelines, 5 VRMA clip URLs, 11 moods and crossfade/face-safe settings. |
| `/api/photo_booth/mood` | POST | `{mood, conflicts?, expressions?, humanoid_bones?, has_lookat?}`; returns `face_safe_expressions`, `pose` and `crossfade_k`. |

Uploads are capped at 200 MiB (the existing `MAX_VRM_BYTES`); saved names are
restricted to letters, digits, spaces, `_` and `-`; paths are resolved and
checked against `assets/poses/`.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_body_spec.py tests\test_pose_parity.py tests\test_studio_server.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_studio_numeric.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_photo_booth_utils.py tests\test_photo_booth_server.py tests\test_photo_booth_browser.py -q
$env:EVELYN_STUDIO_HEADED=1
.\.venv\Scripts\python.exe -m pytest tests\test_studio_numeric.py::test_studio_scrub_perf_headed -q
$env:EVELYN_PHOTO_BOOTH_HEADED=1
.\.venv\Scripts\python.exe -m pytest tests\test_photo_booth_browser.py::test_photo_booth_headed_recording_hard_cap_and_playback_quality -q
```

The headed benchmark is opt-in because headless Chromium on Windows throttles
`requestAnimationFrame` to roughly 12 Hz even for a blank page. The smoke test
still verifies the model, every starter document, console errors and a PNG
capture headlessly.

The Photo Booth headed test is also opt-in because it records for the full 15
seconds in a real browser window. **Manual/headed-only checks:** run the
`EVELYN_PHOTO_BOOTH_HEADED=1` test above (or `tools\studio.py --photo-booth`),
open **Capture**, click **Start recording** and confirm the red-dot
`REC 0:0x / 0:15` indicator is visibly drawn over the viewport with the button
reading **Stop recording**. Leave it alone until the 15 second cap; the button
returns to **Start recording**, the indicator disappears, a `.webm` downloads
and the status reports `15 second limit reached`. Play the downloaded file in a
media player to confirm the model and solid background are visible. In a headed
Playwright run on Windows Chromium (2026-12-27), the check passed (VP9 WebM,
15.0 s reason/duration, decoded playback frame non-uniform with the model drawn)
and the mid-recording screenshot showed the indicator at `REC 0:01 / 0:15`.

## Known limits (Step 17)

- No LLM prompt wiring yet; the exporter is ready but the director does not
  consume it.
- No IK: poses are authored in joint space, so a hand near the chin must be
  tuned against the rig. The collision guard reports contact but does not solve
  it.
- The gizmo writes back into the nearest matching spec axis and rounds to 0.5
  degrees; bones outside the spec can be rotated for inspection but are not
  saved.
- The Studio is a desktop authoring tool, not a mobile layout; it assumes a
  keyboard and a reasonably wide window.
