# Step 16f report — rest-relative pose gestures

Date: 2026-12-24  
Branch: `step16f-pose-gestures` (from `origin/main` at `df4df6a`; includes cherry-picked Step 17 commit `88ee877`)  
Status: implementation complete; [PR #41](https://github.com/larper6767-p/MIMI/pull/41) open, **not merged**.

## Summary

The Step 16e arm/hand/talking VRMA clips were authored relative to a T-pose,
so playing them from Evelyn's rest pose produced folded or raised arms.  This
change replaces all broken arm/hand/talking VRMA clips with rest-relative
body-spec pose timelines played through the Step 17 pose player, and keeps the
working head-only/idle VRMA clips (`idle_a`, `idle_b`, `nod`, `shake`, `tilt`).

- Added `assets/poses/gestures/` with 12 validated timelines and `manifest.json`:
  9 body gestures (`wave`, `explain`, `shrug`, `point`, `think`, `cheer`, `hug`,
  `count`, `heart`) and 3 talking gestures (`talking_1`, `talking_2`,
  `talking_3`).
- Starter poses are reused where they match: `wave`, `shrug`,
  `count_three` (for `count`), `heart_hands` (for `heart`), and `explain`.
  The other gestures and talking timelines use the same semantic body-spec
  vocabulary.  Each timeline has an explicit 0.2 s rest hold at the start (and
  rest at both ends) so the first rendered frame is rest even when a slow
  renderer clamps `dt`.
- `src/avatar/vrm_gestures.py` validates the manifest and each timeline through
  the Step 17 body spec, resolves files only inside the gesture directory, and
  carries `raised_arms` metadata.
- `VrmRenderer` now routes body tags and touch shortcuts to pose timelines
  (`gesture_for_tag` -> `play_body_gesture`), and the talking scheduler uses
  `talking_1..3` through the pose player with 3–8 s config gating, no repeats,
  duration completion, and interruption by touch/body tags/speech changes.
- `caps.gestures` advertises canonical timeline names, tags, and legacy aliases
  so `config/body_actions.json` `motion_any` gates keep working; `caps=None`
  and Live2D prompt paths are unchanged.
- Retained VRMA manifest: only `idle_a`, `idle_b`, `nod`, `shake`, `tilt`.
- `tools/make_vrma_clips.py` now emits only those five retained clips so
  rerunning it cannot recreate the removed gestures.

## Deletion vs track stripping

**Approach:** deleted the 13 replaced VRMA files outright and removed their
manifest entries:

`cheer`, `counting_fingers`, `hands_open_explain`, `heart_hands`, `hug_self`,
`point_forward`, `shrug`, `talking_1`, `talking_2`, `talking_3`, `think_chin`,
`wave`, `wave_big`.

**Why:** those clips encoded T-pose-relative rotations.  Stripping only the
shoulder/arm/hand tracks would have left near-empty or misleading files and
stale names in the VRMA manifest.  Deleting them makes the retained VRMA set
truthful; compatibility for old names lives in the gesture manifest aliases
and `caps.gestures` (`wave_big`, `hands_open_explain`, `point_forward`,
`think_chin`, `hug_self`, `counting_fingers`, `heart_hands`, `shrug`, plus
the `cheer`/`excited` aliases).  Regenerating the five retained clips from the
updated generator was checked in memory and is byte-identical to the committed
`.vrma` files; the generator manifest also matches the committed manifest.

## Gesture timelines and raised arms

| Timeline | Kind | Duration | `raised_arms` | Notes |
|---|---|---:|---|---|
| `wave` | gesture | 3.0 s | right | starter `wave`; max right raise 96° |
| `explain` | gesture | 3.2 s | left, right | starter `explain`; right 40°, left 14° |
| `shrug` | gesture | 2.4 s | left, right | starter `shrug`; both 16° |
| `point` | gesture | 2.6 s | right | right 35° |
| `think` | gesture | 3.0 s | right | right 55° toward chin |
| `cheer` | gesture | 2.4 s | left, right | both 118° raised |
| `hug` | gesture | 3.2 s | none | self-hug; arms fold inward |
| `count` | gesture | 4.2 s | right | starter `count_three`; right 30° |
| `heart` | gesture | 3.0 s | left, right | starter `heart_hands`; both 24° |
| `talking_1` | talking | 2.8 s | none | small right palm-up |
| `talking_2` | talking | 3.0 s | none | small left palm-up |
| `talking_3` | talking | 3.2 s | none | right explaining/point beat |

The explicit `raised_arms` list documents the arms that are intentionally
allowed to move above the rest/T-pose safety check; non-raised upper arms are
tested to never move closer to T-pose than rest.

## Numeric Chromium verification

Command:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_vrm_arm_numeric.py -q -s
```

Result: **3 passed in 171.23 s**.  The test samples explicitly at t=0
(before the first rendered frame), the first rendered frame, mid, last frame,
and during fade-in/fade-out.  It opens the real `web/vrm` page in Chromium and
drives real MIMI2 (`characters/MIMI2.vrm`) plus the local second red/white
model MIMI (`characters/vrm/96ac8db67bfd0ddf6a2ab60ac0801c7f413cb1b9.vrm`;
override with `STEP16F_SECOND_MODEL`).  For every one of the 12 timelines it
checks the sampled arm bones and clearances.

Checks and measured results:

- Arms equal rest within 1° at start and end, including fade-in/out:
  **0.00° max error** for all 12 timelines on both models.
- Non-raised upper arms never get closer to T-pose than rest; documented raised
  sides match `raised_arms`.
- Hand clearance thresholds: head **>= 0.05 m**, torso **>= 0.04 m** (50 mm /
  40 mm).  Worst measured values on MIMI2 are **0.172 m from the head** and
  **0.119 m from the torso** (both on `hug`); MIMI matches within millimetres.
- Every gesture visibly moves: `moved` ranged **60.6°–130.0°** on MIMI2
  (`point` 60.6°, `think` 130.0°) and **60.6°–130.0°** on MIMI.
- Finger curl sign, pose-layer finger precedence, and per-arm-joint clamp
  checks also pass.

MIMI2 per-timeline metrics (hand clearance pairs are the two sampled hands;
MIMI matches within 0.1° of motion and has the same minimum clearances, 0.172 m
head and 0.119 m torso on `hug`):

| Gesture | Duration | Move | Head clearance | Torso clearance | Rest error |
|---|---:|---:|---|---|---|
| `wave` | 3.00 s | 96.0° | 0.558 / 0.547 m | 0.284 / 0.284 m | 0.00° |
| `explain` | 3.20 s | 67.9° | 0.468 / 0.447 m | 0.227 / 0.284 m | 0.00° |
| `shrug` | 2.40 s | 81.3° | 0.387 / 0.387 m | 0.272 / 0.272 m | 0.00° |
| `point` | 2.60 s | 60.6° | 0.558 / 0.549 m | 0.284 / 0.284 m | 0.00° |
| `think` | 3.00 s | 130.0° | 0.558 / 0.226 m | 0.284 / 0.180 m | 0.00° |
| `cheer` | 2.40 s | 117.6° | 0.478 / 0.478 m | 0.284 / 0.284 m | 0.00° |
| `hug` | 3.20 s | 115.8° | 0.238 / 0.172 m | 0.119 / 0.168 m | 0.00° |
| `count` | 4.20 s | 82.0° | 0.558 / 0.388 m | 0.282 / 0.269 m | 0.00° |
| `heart` | 3.00 s | 107.8° | 0.280 / 0.280 m | 0.239 / 0.233 m | 0.00° |
| `talking_1` | 2.80 s | 73.2° | 0.558 / 0.352 m | 0.283 / 0.167 m | 0.00° |
| `talking_2` | 3.00 s | 77.2° | 0.341 / 0.558 m | 0.161 / 0.283 m | 0.00° |
| `talking_3` | 3.20 s | 83.8° | 0.558 / 0.310 m | 0.283 / 0.173 m | 0.00° |

## Screenshot strips

Six 6-frame strips were rendered from real MIMI2 (`characters/MIMI2.vrm`) via
the real Chromium page at half speed and assembled with labels:

- `READMES/step16f/talking_1_strip.png` (1644×421)
- `READMES/step16f/wave_strip.png` (1644×421)
- `READMES/step16f/shrug_strip.png` (1644×421)
- `READMES/step16f/think_strip.png` (1644×421)
- `READMES/step16f/cheer_strip.png` (1644×421)
- `READMES/step16f/hug_strip.png` (1644×421)

Visual inspection confirmed the poses render distinctly and start/return to
rest: `explain` presents a palm, `shrug` lifts elbows, `point` extends an arm,
`think` brings a hand toward the chin, `cheer` raises both arms, `hug` folds
both arms across the chest, `count` counts fingers, `heart` brings hands
together, and `talking_1` uses a small right-hand talking beat.

## Model used by the Step 17 Studio screenshots

The user noted that the Step 17 Studio screenshots show a red/white outfit
model and suggested it was not MIMI2.  Repository evidence contradicts that
premise: the Studio hardcodes `/characters/MIMI2.vrm` in
`web/studio/studio.js` (`loadModelUrl('/characters/MIMI2.vrm', 'MIMI2.vrm')`),
and the screenshots in `READMES/step17_views/` (`studio_body_spec.png`,
`studio_think.png`, `studio_wave_timeline.png`) depict that same red/white
short-dress green-haired MIMI2 model used by the pet and numeric tests.
Separately, this PR also verifies the local red/white long-dress MIMI variant
(`characters/vrm/96ac8db67bfd0ddf6a2ab60ac0801c7f413cb1b9.vrm`) as a second
real model; both models produce equivalent numeric results and safety margins.

## Performance with a gesture playing

Command (headed display, Intel GPU):
```powershell
$env:EVELYN_STEP16F_HEADED = '1'
.\.venv\Scripts\python.exe -m pytest tests/test_vrm_gesture_perf.py -q -s
```

Measured:
```
[gesture-perf] windows=3 average_fps=48.0 min_fps=48.0 bounds_recomputes=0 long_tasks=0 gl=ANGLE (Intel, Intel(R) Graphics (0x0000A7AB) Direct3D11 vs_5_0 ps_5_0, D3D11)
1 passed in 16.71s
```

- Real `web/vrm` page, MIMI2, `wave` pose timeline looping (`loops=2`), 640×800
  viewport, three full 1 s perf windows while the pose layer is active
  (`pose.name == "wave"`, weight > 0.95).
- **>= 30 fps:** average **48.0 fps**, minimum window **48.0 fps**.
- **0 long tasks** (both avatar perf windows and an independent
  `PerformanceObserver`).
- **0 bounds recomputes**.
- Headless Chromium on this machine uses SwiftShader and renders the VRM page
  at ~8–10 fps (and reports long tasks from software rasterization), so the
  headless numeric tests remain playback/determinism checks while this fps gate
  follows the repo's opt-in headed convention (`EVELYN_STUDIO_HEADED=1` for the
  Studio scrub benchmark).

## Live2D and regression verification

- Full test suite:
  `.\.venv\Scripts\python.exe -m pytest -q` -> **1578 passed, 5 skipped in
  432.44 s (0:07:12)**.  Skips were the two live-data aliveness tests, one
  voice-id masking test, and the two opt-in headed perf tests (the Step 16f
  perf test was then run separately with `EVELYN_STEP16F_HEADED=1` and passed
  as shown above).
- Live2D goldens (`tests/test_avatar_widget_golden.py`) and VRM/body prompt
  tests passed inside that full run (Live2D code paths untouched).
- Focused suites already run while developing: `test_vrm_renderer.py`,
  `test_vrm_animations.py`, `test_vrm_gestures.py`, `test_body_prompt.py`
  (104 passed together), plus `test_vrm_pose_player.py`, `test_body_spec.py`,
  `test_vrm_arm_numeric.py`, and `test_vrm_gesture_perf.py`.

## PR #29 topology

PR #29 (`step17-body-spec-studio`) was **already merged** into
`step16e-vrm-arm-gestures` at merge commit `f858895` (its original commit is
`790f355`).  It is not open, so it cannot/does not need rebasing onto this fix;
instead, this branch includes the Step 17 body-spec/pose-player/Studio content
directly on top of `main` (`88ee877`).

## Not done / couldn't verify

- Not merged: this PR is intentionally left open for review.
- The Step 17 Studio screenshots were not re-rendered, because the task was a
  Step 16f gesture bugfix; their model identity was checked from source and
  existing image assets as reported above.
- Live2D runtime was verified through its golden/unit tests in the full suite;
  no interactive Live2D GUI session or microphone/audio hardware was exercised
  for this VRM-only change.
- Performance was verified only on this machine's headed Chromium with the
  Intel D3D11 GPU; headless SwiftShader cannot meet 30 fps and hardware-specific
  frame rates on other GPUs were not measured.
- No automated visual perceptual diff was added for the rendered strips; strips
  were inspected manually, and numeric bone/clearance checks cover the geometry.
- Only MIMI2 and the local second model MIMI were exercised numerically;
  other local VRM variants (`MIMI3`, `MIMI4`) were not part of the committed
  assertions, though `STEP16F_SECOND_MODEL` can point at them.
- The pre-existing local tracked changes preserved in `stash@{0}` were not
  committed or dropped; `.env` was untouched.
