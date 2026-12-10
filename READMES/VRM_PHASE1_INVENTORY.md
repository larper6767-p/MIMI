# VRM Phase 1 — Step 0 inventory and approved intent table

Branch: `vrm-phase1` (from `main` @ `0083bd4`)
Baseline: **965 passed, 2 skipped, 0 failed** (`QT_QPA_PLATFORM=offscreen .\.venv\Scripts\python.exe -m pytest tests\ -q`)
Pre-existing skips: `tests/test_aliveness.py:219` and `:227` (live memory/summaries absent from this checkout).

This file records the coupling inventory for the Live2D renderer and the intent
table approved before Step 1. It is intentionally about **this checkout**; where
the original brief described a different code shape, the difference is noted in
section 7.

---

## 1. Approved decisions

1. **Intent set** is limited to the parameters in section 3. Everything else
   stays `raw.<Name>`. No new semantic intents are invented for
   model-specific params (switches, brows, cheek, mouth skew, physics outputs).
2. **Left/right is anatomical** everywhere: `eye.left.*` is the character's own
   left eye. VRM uses anatomical names (`leftEye`, `blinkLeft`), so this avoids
   a flip in Phase 2.
3. **Semantic signs** (renderer-independent):
   - `yaw +` = turn toward the character's left
   - `pitch +` = look up
   - `roll +` = tilt toward the character's left shoulder
   - `eyes.x +` = gaze toward the character's left
   - `eyes.y +` = look up
   Live2D signs live in `config/avatar_maps/live2d.json` and are verified
   empirically (section 8). No Live2D sign is assumed in the semantic layer.
4. **Eye-open range** is `0..1.9`, with `1.0` = normally open (identity mapping
   to Live2D). Values above `1.0` mean "wide"; future renderers clamp to `1.0`.
5. **Mouth form is piecewise**: `mouth.smile` is `-1..1`; positive values map
   `x1`, negative values map `x2` (so `-1 -> -2` in Live2D). Implemented as
   `{"param": "ParamMouthForm", "pos_scale": 1.0, "neg_scale": 2.0}`.
6. **Drag physics** is translated on load: read the existing
   `config/drag_physics.json` unchanged, convert targets with
   `params_to_intents`, keep unmapped names as `raw.*`, and never rewrite the
   user's file. No behavior change.
7. **Tongue** is `ParamTongueOut -> mouth.tongue_out` (`0..1`).
   `ParamTongue_S1` / `ParamTongue_S2` are physics outputs and stay `raw.*`
   (and stay in `behavior_director.py`'s physics-owned list).
8. `is_body_enabled()` is **not** added in Step 1. When it is added in Step 3,
   it replaces the private read at `src/app.py:2945`:
   `getattr(self.face, "_body_enabled", True)`.

---

## 2. Renderer / intent vocabulary

| Intent | Unit / range | Notes |
|---|---|---|
| `head.yaw` | degrees, -30..30 | + = character's left |
| `head.pitch` | degrees, -30..30 | + = up |
| `head.roll` | degrees, -30..30 | + = toward character's left shoulder |
| `face.yaw` | degrees, -30..30 | physics/face-deform input |
| `face.pitch` | degrees, -30..30 | physics/face-deform input |
| `face.roll` | degrees, -30..30 | physics/face-deform input |
| `body.yaw` | degrees, -10..10 | + = character's left |
| `body.pitch` | degrees, -10..10 | + = up/forward lean-in |
| `body.roll` | degrees, -10..10 | + = toward character's left shoulder |
| `chest.yaw` | degrees, -10..10 | + = character's left |
| `chest.pitch` | degrees, -10..10 | + = up/forward lean-in |
| `shoulders.yaw` | degrees, -10..10 | + = character's left |
| `shoulders.pitch` | degrees, -10..10 | + = up |
| `eyes.x` | -1..1 | + = character's left |
| `eyes.y` | -1..1 | + = up |
| `eye.left.open` | 0..1.9 | 1.0 = normally open, >1.0 = wide |
| `eye.right.open` | 0..1.9 | 1.0 = normally open, >1.0 = wide |
| `eye.left.smile` | 0..1 | character's left eye smile |
| `eye.right.smile` | 0..1 | character's right eye smile |
| `mouth.open` | 0..1 | |
| `mouth.smile` | -1..1 | piecewise map: + x1, - x2 |
| `mouth.tongue_out` | 0..1 | |
| `breath` | 0..1 | |
| `raw.<Name>` | passthrough | exact param name, no scale/sign/offset |

---

## 3. Full parameter inventory and final mapping

Legend: `BA` = `config/body_actions.json`, `BM` = `config/live2d_moods.json`,
`BL` = `config/live2d.json`, `BT` = `src/body_tags.py`,
`BD` = `src/behavior_director.py`, `LF` = `src/live2d_face.py`,
`LS` = `src/lipsync.py`, `APP` = `src/app.py`,
`DP` = `src/core/drag_physics.py` (and its config comments).

### 3.1 Semantic params

| Param | Files | Meaning | Final mapping |
|---|---|---|---|
| `ParamAngleX` | BA, BD, LF | Head yaw, ±30° (`Face Left/Right`) | `head.yaw` |
| `ParamAngleY` | BA, BD, LF | Head pitch, ±30° (`Face Up/Down`) | `head.pitch` |
| `ParamAngleZ` | BA, BM, BD, LF | Head roll, ±30° (`Face Lean`) | `head.roll` |
| `ParamFaceAngleX` | DP | Face X (physics input; never written by app) | `face.yaw` |
| `ParamFaceAngleY` | model cdi3 | Face Y (physics input; never written by app) | `face.pitch` |
| `ParamFaceAngleZ` | model cdi3 | Face Z (physics input; never written by app) | `face.roll` |
| `ParamBodyAngleX0` | BD, LF | Torso X (lateral drift) | `body.yaw` |
| `ParamBodyAngleY0` | BL, APP, BD, LF | Torso Y (lean-in; `lean_param`) | `body.pitch` |
| `ParamBodyAngleZ0` | BD, DP, LF | Torso Z (secondary drift) | `body.roll` |
| `ParamChestAngleX` | DP | Chest X (never written by app) | `chest.yaw` |
| `ParamChestAngleY` | BD | Chest Y (lean candidate) | `chest.pitch` |
| `ParamShoulderAngleX` | model cdi3 | Shoulder X (never written by app) | `shoulders.yaw` |
| `ParamShoulderAngleY` | model cdi3 | Shoulder Y (never written by app) | `shoulders.pitch` |
| `ParamEyeBallX` | BA, BM, BD, LF | Eyeball X | `eyes.x` |
| `ParamEyeBallY` | BA, BM, BD, LF | Eyeball Y | `eyes.y` |
| `ParamEyeLOpen` | BA, BM, BD, LF | Left eye open, `0..1.9` (1 = normal) | `eye.left.open` |
| `ParamEyeROpen` | BA, BM, BD, LF | Right eye open | `eye.right.open` |
| `ParamEyeLSmile` | BM, LF | Left eye smile | `eye.left.smile` |
| `ParamEyeRSmile` | BM, LF | Right eye smile | `eye.right.smile` |
| `ParamMouthOpenY` | BM, LS, LF | Mouth open, `0..1` | `mouth.open` |
| `ParamMouthForm` | BM, LF | Mouth form, `-2..1` (`Mouth Smile`) | `mouth.smile` (piecewise) |
| `ParamTongueOut` | LF | Tongue out, `0..1` | `mouth.tongue_out` |
| `ParamBreath` | BD, DP, LF | Breath, `0..1` | `breath` |

### 3.2 Everything else stays raw

The following are real model params but **not** semantic intents. They pass
through as `raw.<Name>` when a caller needs to address them; the intent layer
does not interpret them.

| Param / family | Files | Meaning |
|---|---|---|
| `ParamSwitch1` | BA(fx), BM, BT, LF | Face dark |
| `ParamSwitch2` | BA(fx), BM, BT, LF | Blush |
| `ParamSwitch3` | BA(fx), BM, BT, LF | Blood |
| `ParamSwitch4` | BA(comment), BM, LF | Angry |
| `ParamSwitch5` | BA(comment), BM, LF | Star eyes |
| `ParamSwitch6` | BA(comment), BM, LF | White eyes |
| `ParamSwitch7` | BA(comment), BM, LF | Tears shimmer |
| `ParamSwitch8` | BA(comment), BM, LF | Heart eyes |
| `ParamSwitch9` | BA(fx), BM, BT, LF | Tears |
| `ParamSwitch10` | BA(fx), BT, LF | Right hand up (character's right) |
| `ParamSwitch11` | BA(fx), BT, LF | Left hand up |
| `ParamSwitch21` | BA(comment), BM, LF | Highlight gone |
| `ParamBrowLY` | BM, LF | Brow height (`-1..1`) |
| `ParamBrowRY` | BM, LF | Brow height (`-1..1`) |
| `ParamBrowLForm` | BM, LF | Brow shape |
| `ParamBrowRForm` | BM, LF | Brow shape |
| `ParamMouthX` | LF | Mouth skew (`-1..1`; never written) |
| `ParamCheekPuff` | LF | Cheek puff (`0..1`; never written) |
| `ParamEar_smile` | BD (comment) | Ear smile; physics-owned |
| `ParamMouthAngleX` | BD | Inside-mouth X, physics |
| `ParamMouthX2` | BD | Mouth skew + tongue, physics |
| `ParamMouthX_EYE` | BD | Mouth skew eye, physics |
| `ParamTongue_S1`, `ParamTongue_S2` | BD | Tongue physics |
| `ParamHipAngleX0`, `ParamHipAngleZ0`, `ParamHipAngleZ00` | model cdi3 / physics | Hip inputs |
| `ParamBodyAngleRX`, `RY`, `RZ` | model cdi3 | Body displacement |
| `ParamAnglePX`, `PY` | model cdi3 / physics | Head physics inputs |
| `ParamBodyAngleXVin`, `Vin2`, `Vout`, `Vout2`, `Vout3` | physics3 | Body-angle physics internals |
| `ParamInput_*`, `ParamSwitchCtrl_*`, `ParamPhysicsRAM_*`, `ParamBodyOutput_*` | physics3 | Rig internals |
| `Param_Angle_Rotation_{1..21}_ArtMesh{219,220}` | BD | Tail physics (42 generated params) |
| `AnimeAngry`, `AnimeAngry2` | model cdi3 / physics | Art-mesh rotation |
| `EyeBall_X`, `EyeBall_Y`, `Eye_*`, `EyeLash_*`, `EyeLight_*`, `EyeCry_*` | physics3 | Eye art-mesh physics |
| `Hair*`, `HanfFront*`, `SillyHair*`, `Ear_*`, `Chest_*`, `ClothesHand_*`, `Close*`, `Leg_*`, `BowSkirt*` | physics3 / `DP` | Hair/cloth/skirt/leg physics outputs |

Regex noise that is **not** a model param: `ParamById`,
`ParamDefaultById`, `ParamIds`, `ParamMaxById`, `ParamMinById`, `ParamSpec`,
`ParamValueById`, `Parameter`, `Parameters`; bare `ParamSwitch` is an f-string
prefix/comment.

### 3.3 Layering semantics to preserve

From `_flush_params` in `src/live2d_face.py`:

- **Additive on the mood base:** `ParamAngleX/Y/Z`, `ParamBodyAngleX0/Z0`,
  `ParamEyeBallX/Y`.
- **Absolute/override:** `ParamEyeLOpen/ROpen`, `ParamMouthOpenY`,
  `ParamMouthForm`, `ParamBreath` (`always_proc`).
- This per-param split is separate from `DirectorFrame.additive` vs
  `.override`. The intent layer must feed the existing write path; it must not
  re-derive layering from the dict name.

---

## 4. `src/app.py` `self.face.*` inventory

### 4.1 Renderer contract used by the app

| Member | Calls | Lines |
|---|---|---|
| `update_art` | 6 | 1365, 2008, 2241, 2245, 2252, 2260 |
| `apply_frame` | 5 | 1490, 2216, 2475, 2496, 2528 |
| `visible_frame` | 5 | 2367, 2456, 2482, 2581, 3001 |
| `set_model_scale` | 4 | 1247, 1660, 2986, 2998 |
| `set_model_offset` | 4 | 1248, 1661, 2987, 2999 |
| `set_behavior_director` | 2 | 1635, 1666 |
| `set_liveliness` | 2 | 1628, 1665 |
| `get_model_scale` | 1 | 2520 |
| `get_model_offset` | 1 | 2522 |
| `px_per_unit` | 1 | 2370 |
| `hit_test` | 1 | 2425 |
| `feed_cursor` | 1 | 2384 |
| `set_idle_enabled` | 1 | 1602 |
| `set_fps` | 1 | 1250 |
| `set_mouth_envelope` | 1 | 2033 |
| `clear_mouth_envelope` | 1 | 2037 |
| `note_speech_start` | 1 | 2028 |
| `apply_body_actions` | 1 | 2066 |
| `play_touch_gesture` | 1 | 2742 |
| `play_motion` | 1 | 2847 |
| `stop_motion` | 1 | 2845 |
| `motion_is_playing` | 1 | 2844 |
| `known_moods` | 1 | 1252 |
| `reload_emotions` | 1 | 3016 |
| `set_drag_physics_enabled` | 1 | 2809 (via `getattr`) |

`hasattr` guards: `note_speech_start`, `set_mouth_envelope`,
`clear_mouth_envelope`, `apply_body_actions`.

### 4.2 Qt geometry (not part of the renderer protocol)

| Member | Calls | Lines |
|---|---|---|
| `x()` | 4 | 2312, 2384, 2423, 2594 |
| `y()` | 4 | 2313, 2385, 2424, 2594 |
| `setGeometry` | 1 | 1483 |
| `setMouseTracking` | 1 | 1331 |

### 4.3 Private members (4, not 3)

| Member | Access | Line | Step 3 replacement |
|---|---|---|---|
| `_body_log_enabled` | write | 1245 | `set_body_log_enabled(bool)` |
| `_snapshot_publisher` | write | 1246 | `set_snapshot_publisher(cb)` |
| `_motions` | read (`"scene1" in ...`) | 2842 | `motion_names()` |
| `_body_enabled` | read via `getattr` | 2945 | `is_body_enabled()` |

Also: `configure_opengl_format()` at line 3069, `Live2DWidget(...)` at line
1218, availability probe/import at lines 140-153.

---

## 5. Baselines and environment

- Python 3.14.7 venv (`.venv`) from `requirements.lock` + `requirements-dev.txt`.
- `pytest` gate: **965 passed, 2 skipped** in 38 s.
- No pre-existing failures to grandfather.

---

## 6. Step 1 checks (to be filled after implementation)

- Intent constants and `live2d_map` round-trips: see `tests/test_avatar_intents.py`.
- Empirical Live2D sign verification: see section 8.

---

## 7. Drift between the original brief and this checkout

1. **Drag physics**: `config/drag_physics.json` targets physics-output params
   (hair/fringe/clothes/skirt/ears/body), not semantic params. Only
   `ParamFaceAngleX`, `ParamChestAngleX`, `ParamBodyAngleZ0`, `ParamBreath`
   appear in the module docstring; the first two are never written. The plan is
   therefore: translate on load with `params_to_intents`, unmapped -> `raw.*`,
   and keep the file untouched.
2. **Tongue**: the real param is `ParamTongueOut`, not `ParamTongue`.
3. **Eye-open range** is `0..1.9` (moods use up to 1.8), not `0..1`.
4. **Mouth form** is `-2..1`; `mouth.smile` is `-1..1` with a piecewise map.
5. **L/R naming**: the app's old `wink:left/right` tags are documented as
   screen-side, while this phase uses anatomical L/R. The translation happens
   in Step 7 (body actions), not in the intent map.
6. **Sign evidence conflicts**: `_tick_cursor` (cursor-right -> `+ParamAngleX`,
   cursor-below -> `+ParamAngleY`) and `body_actions` (`look:up` ->
   `+ParamAngleY`, `look:up` eye -> `-ParamEyeBallY`) disagree on direction.
   Phase 1 parity does not depend on resolving this; the cursor path stays
   renderer-local. Signs are verified in section 8.
7. **`lean_param`** can be `ParamBodyAngleY0` or `ParamChestAngleY`.
   `params_to_intents` maps both to `body.pitch`/`chest.pitch`; the director
   translates the configured lean param to its intent in Step 5.
8. **Switch source of truth**: `config/body_actions.json` enables
   `hand_right`/`hand_left`; `body_tags.py`'s fallback defaults disable them.
   Runtime uses the config. Capabilities should report the loaded config.
9. Line counts in the brief are slightly stale (`live2d_face.py` 1,259;
   `app.py` ~3,000). No action.

---

## 8. Empirical Live2D sign verification (Step 1)

Method: render `Live2DWidget` with idle/director/body/lip-sync disabled, set one
param to `-value`, `0`, and `+value`, and capture the framebuffer. The
`screenshots/` results are compared visually. The signs below are for the
**Live2D map only**; the semantic layer always uses section 1.3.

| Intent | Param | Test | Observed | Sign |
|---|---|---|---|---|
| `head.yaw` | `ParamAngleX` | ±10° | pending | pending |
| `head.pitch` | `ParamAngleY` | ±10° | pending | pending |
| `head.roll` | `ParamAngleZ` | ±10° | pending | pending |
| `body.yaw` | `ParamBodyAngleX0` | ±10° | pending | pending |
| `body.pitch` | `ParamBodyAngleY0` | ±10° | pending | pending |
| `body.roll` | `ParamBodyAngleZ0` | ±10° | pending | pending |
| `chest.yaw` | `ParamChestAngleX` | ±10° | pending | pending |
| `chest.pitch` | `ParamChestAngleY` | ±10° | pending | pending |
| `face.yaw` | `ParamFaceAngleX` | ±10° | pending | pending |
| `face.pitch` | `ParamFaceAngleY` | ±10° | pending | pending |
| `face.roll` | `ParamFaceAngleZ` | ±10° | pending | pending |
| `shoulders.yaw` | `ParamShoulderAngleX` | ±10° | pending | pending |
| `shoulders.pitch` | `ParamShoulderAngleY` | ±10° | pending | pending |
| `eyes.x` | `ParamEyeBallX` | ±0.5 | pending | pending |
| `eyes.y` | `ParamEyeBallY` | ±0.5 | pending | pending |
| `eye.left.open` | `ParamEyeLOpen` | 0 / 1.9 | identity | n/a |
| `eye.right.open` | `ParamEyeROpen` | 0 / 1.9 | identity | n/a |
| `eye.left.smile` | `ParamEyeLSmile` | 0 / 1 | identity | n/a |
| `eye.right.smile` | `ParamEyeRSmile` | 0 / 1 | identity | n/a |
| `mouth.open` | `ParamMouthOpenY` | 0 / 1 | identity | n/a |
| `mouth.smile` | `ParamMouthForm` | -1 / +1 | piecewise | n/a |
| `mouth.tongue_out` | `ParamTongueOut` | 0 / 1 | identity | n/a |
| `breath` | `ParamBreath` | 0 / 1 | identity | n/a |
