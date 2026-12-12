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
   - `pitch +` = chin up / rotate back (head, face, body, chest, shoulders)
   - `roll +` = tilt toward the character's left shoulder
   - `eyes.x +` = gaze toward the character's left
   - `eyes.y +` = look up
   Leaning in is **negative pitch**. Live2D signs live in
   `config/avatar_maps/live2d.json` and are verified empirically where the
   rig exposes the motion (section 8). No Live2D sign is assumed in the
   semantic layer.
4. **Eye-open range** is `0..1.9`, with `1.0` = normally open (identity mapping
   to Live2D). Values above `1.0` mean "wide"; future renderers clamp to `1.0`.
5. **Mouth form is identity**: `mouth.smile` is `-1..1` and maps linearly to
   `ParamMouthForm` (`scale 1.0`, no piecewise scaling). The runtime parameter
   range is `-1..1`; the old `-2..1` note was stale. Implemented as
   `{"param": "ParamMouthForm", "scale": 1.0, "offset": 0.0, "sign": 1.0}`.
6. **Drag physics** is translated on load: read the existing
   `config/drag_physics.json` unchanged, convert targets with
   `params_to_intents`, keep unmapped names as `raw.*`, and never rewrite the
   user's file. No behavior change.
7. **Tongue** is `ParamTongueOut -> mouth.tongue_out` (`0..1`).
   `ParamTongue_S1` / `ParamTongue_S2` are physics outputs and stay `raw.*`
   (and stay in `behavior_director.py`'s physics-owned list).
8. `is_body_enabled()` was added in Step 3 and replaces the private read at
   `src/app.py:2945`: `getattr(self.face, "_body_enabled", True)`.

---

## 2. Renderer / intent vocabulary

| Intent | Unit / range | Notes |
|---|---|---|
| `head.yaw` | degrees, -30..30 | + = character's left |
| `head.pitch` | degrees, -30..30 | + = chin up / rotate back |
| `head.roll` | degrees, -30..30 | + = toward character's left shoulder |
| `face.yaw` | degrees, -30..30 | physics-owned on this model, not writable |
| `face.pitch` | degrees, -30..30 | physics-owned on this model, not writable |
| `face.roll` | degrees, -30..30 | physics-owned on this model, not writable |
| `body.yaw` | degrees, -10..10 | + = character's left |
| `body.pitch` | degrees, -10..10 | + = chin up / rotate back; lean-in is negative |
| `body.roll` | degrees, -10..10 | + = toward character's left shoulder |
| `chest.yaw` | degrees, -10..10 | physics-owned on this model, not writable |
| `chest.pitch` | degrees, -10..10 | physics-owned on this model, not writable |
| `shoulders.yaw` | degrees, -10..10 | physics-owned on this model, not writable |
| `shoulders.pitch` | degrees, -10..10 | physics-owned on this model, not writable |
| `eyes.x` | -1..1 | + = character's left |
| `eyes.y` | -1..1 | + = up |
| `eye.left.open` | 0..1.9 | 1.0 = normally open, >1.0 = wide |
| `eye.right.open` | 0..1.9 | 1.0 = normally open, >1.0 = wide |
| `eye.left.smile` | 0..1 | character's left eye smile |
| `eye.right.smile` | 0..1 | character's right eye smile |
| `mouth.open` | 0..1 | |
| `mouth.smile` | -1..1 | identity map |
| `mouth.tongue_out` | 0..1 | |
| `breath` | 0..1 | |
| `raw.<Name>` | passthrough | exact param name, no scale/sign/offset |

The "physics-owned on this model" notes are **Live2D** notes from Step 0.
On VRM, `chest.yaw`, `chest.pitch`, `shoulders.yaw`, and `shoulders.pitch` are
writable normalized-bone targets (section 12). `face.*`, `eye.*.smile`,
`mouth.tongue_out`, and `raw.*` remain outside the VRM map, so VRM
capabilities do not advertise them.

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
| `ParamFaceAngleX` | DP | Face X (physics-owned output; excluded from writable intents) | `face.yaw` |
| `ParamFaceAngleY` | model cdi3 | Face Y (physics-owned output; excluded from writable intents) | `face.pitch` |
| `ParamFaceAngleZ` | model cdi3 | Face Z (physics-owned output; excluded from writable intents) | `face.roll` |
| `ParamBodyAngleX0` | BD, LF | Torso X (lateral drift) | `body.yaw` |
| `ParamBodyAngleY0` | BL, APP, BD, LF | Torso Y (physics output; raw + = existing lean-in) | `body.pitch` |
| `ParamBodyAngleZ0` | BD, DP, LF | Torso Z (secondary drift) | `body.roll` |
| `ParamChestAngleX` | DP | Chest X (physics-owned output; excluded from writable intents) | `chest.yaw` |
| `ParamChestAngleY` | BD | Chest Y (physics-owned output; excluded from writable intents) | `chest.pitch` |
| `ParamShoulderAngleX` | model cdi3 | Shoulder X (physics-owned output; excluded from writable intents) | `shoulders.yaw` |
| `ParamShoulderAngleY` | model cdi3 | Shoulder Y (physics-owned output; excluded from writable intents) | `shoulders.pitch` |
| `ParamEyeBallX` | BA, BM, BD, LF | Eyeball X | `eyes.x` |
| `ParamEyeBallY` | BA, BM, BD, LF | Eyeball Y | `eyes.y` |
| `ParamEyeLOpen` | BA, BM, BD, LF | Left eye open, `0..1.9` (1 = normal) | `eye.left.open` |
| `ParamEyeROpen` | BA, BM, BD, LF | Right eye open | `eye.right.open` |
| `ParamEyeLSmile` | BM, LF | Left eye smile | `eye.left.smile` |
| `ParamEyeRSmile` | BM, LF | Right eye smile | `eye.right.smile` |
| `ParamMouthOpenY` | BM, LS, LF | Mouth open, `0..1` | `mouth.open` |
| `ParamMouthForm` | BM, LF | Mouth form, runtime `-1..1` (`Mouth Smile`) | `mouth.smile` (identity) |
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
| `dispose` | 1 | 3298 (shutdown) |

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

| Member | Access | Line | Step 3 replacement | Status |
|---|---|---|---|---|
| `_body_log_enabled` | write | 1245 | `set_body_log_enabled(bool)` | applied |
| `_snapshot_publisher` | write | 1246 | `set_snapshot_publisher(cb)` | applied |
| `_motions` | read (`"scene1" in ...`) | 2842 | `motion_names()` | applied |
| `_body_enabled` | read via `getattr` | 2945 | `is_body_enabled()` | applied |

No private member access from `src/app.py` remains. Also:
`configure_opengl_format()` at line 3069, `Live2DWidget(...)` at line 1218,
availability probe/import at lines 140-153.

---

## 5. Baselines and environment

- Python 3.14.7 venv (`.venv`) from `requirements.lock` + `requirements-dev.txt`.
- `pytest` gate: **965 passed, 2 skipped** in 38 s.
- No pre-existing failures to grandfather.

---

## 6. Step 1 checks (complete)

- `src/avatar/intents.py` defines 23 semantic intents plus `raw.<Param>`.
- `src/avatar/live2d_map.py` + `config/avatar_maps/live2d.json` implement
  forward/reverse translation, clamping, raw passthrough, identity mouth form,
  and lean resolution.
- `tests/test_avatar_intents.py`: 41 tests. Full suite after Step 1b:
  **1006 passed, 2 skipped, 0 failed**.
- Empirical Live2D sign verification: see section 8.

### 6.1 Step 2 checks (complete)

- `src/avatar/renderer.py` defines the pure `AvatarRenderer` protocol for the
  app contract in section 4.1. Qt geometry (section 4.2) stays outside it.
- `Live2DWidget` is the first structural implementation; Step 2 does not wire
  the app or change behaviour.
- `tests/test_avatar_renderer.py`: 6 tests (surface, Qt split, fake
  conformance, missing-method rejection, Live2D conformance, pure import).
  Full suite after Step 2: **1012 passed, 2 skipped, 0 failed**.
- Inventory correction: `dispose()` (shutdown) was missing from the first 4.1
  table and is now part of the protocol.

### 6.2 Step 3 checks (complete)

- `src/avatar/renderer.py` now exports the `Capabilities` dataclass with safe
  defaults and adds `capabilities()` to `AvatarRenderer`. The protocol also
  carries `set_intents(additive, override)` and the public accessors added in
  this step (`motion_names`, `is_body_enabled`, `set_body_log_enabled`,
  `set_snapshot_publisher`).
- `Live2DWidget.capabilities()` reports:
  - `moods` from `known_moods()`;
  - `expressions` as registered keys whose configured `.exp3.json` exists;
  - `intents` as mapped intents whose Live2D parameter exists in the loaded
    model;
  - `fx` / `gestures` from enabled `body_actions` entries;
  - `supports_motion_files=True`, `has_lookat` from the head/eye params, and
    `model_id` as the resolved model JSON path.
- The complete fake renderer now lives in `tests/fakes.py` and returns
  `Capabilities`.
- `config/avatar_maps/live2d.json` is loaded into `Live2DWidget`; a missing or
  invalid file logs an error and uses `avatar.live2d_map.builtin_map()`. The
  built-in entries are pinned against the committed JSON by test.
- `set_intents(additive, override)` translates intents through the map and folds
  them into the existing `_proc` path. Nothing calls it from `app.py` yet, so
  legacy behaviour is unchanged.
- Physics-owned outputs are excluded from the writable intent surface; Step 3b
  supersedes the earlier baseline entries (section 6.3).
- Private app accesses replaced: `_body_log_enabled` -> `set_body_log_enabled`,
  `_snapshot_publisher` -> `set_snapshot_publisher`, `_motions` ->
  `motion_names()`, `_body_enabled` -> `is_body_enabled()`.
- `tests/test_avatar_live2d.py`: 7 GUI-marked tests; `tests/fakes.py`; one
  built-in-map test and two renderer-capability tests. Full suite after Step 3:
  **1022 passed, 2 skipped, 0 failed**.

### 6.3 Step 3b checks (complete)

- `Live2DWidget` reads `FileReferences.Physics` from the model JSON and collects
  every `PhysicsSettings[*].Output[*].Destination.Id`. On marin's
  `简.physics3.json` this is 184 unique parameters, including all seven
  `ParamFaceAngle*`, `ParamChestAngle*`, and `ParamShoulderAngle*` targets.
- The seven targets are out of `_SAFE_PARAMS` / `_BASELINE` and the continuous
  additive path again; the Step 2 sets are pinned by test.
- `capabilities()` omits mapped intents whose parameter is physics-owned, and
  `set_intents()` drops both mapped and `raw.*` writes for them with a debug log.
- `_flush_params()` and `_flush_params_direct()` skip physics-owned parameters
  even when a legacy path stages them in `_current` or `_proc`.
- Because the filter uses the whole physics output set, `body.*` and any other
  mapped physics outputs are also absent from `capabilities()` /
  `set_intents()`; existing direct app writes (for example body yaw/roll) are
  unchanged.
- `tests/test_avatar_live2d.py`: 9 GUI-marked tests. Full suite in this checkout
  (Python 3.14): **1004 passed, 22 skipped, 0 failed**; skips are 20 optional
  `chromadb` tests and 2 tests needing live assets.

---

## 7. Drift between the original brief and this checkout

1. **Drag physics**: `config/drag_physics.json` targets physics-output params
   (hair/fringe/clothes/skirt/ears/body), not semantic params. Only
   `ParamFaceAngleX`, `ParamChestAngleX`, `ParamBodyAngleZ0`, `ParamBreath`
   appear in the module docstring; the first two are never written. The plan is
   therefore: translate on load with `params_to_intents`, unmapped -> `raw.*`,
   and keep the file untouched.
2. **Tongue**: the real param is `ParamTongueOut`, not `ParamTongue`.
3. **Eye-open range** is semantic `0..1.9` (moods use up to 1.8); the model
   runtime max is `2.0`. We follow the decision and clamp to `1.9`.
4. **Mouth form** was documented as `-2..1` in `live2d_moods.json`, but the
   runtime `GetParamMinById` reports `-1..1`. Step 1b corrected the comments
   and made `mouth.smile` an identity map (section 8.1).
5. **L/R naming**: the app's old `wink:left/right` tags are documented as
   screen-side, while this phase uses anatomical L/R. The translation happens
   in Step 7 (body actions), not in the intent map.
6. **Sign evidence**: `_tick_cursor` (cursor-right -> `+ParamAngleX`,
   cursor-below -> `+ParamAngleY`) and `body_actions` (`look:up` ->
   `+ParamAngleY`, `look:up` eye -> `-ParamEyeBallY`) disagreed on direction.
   Section 8 measured the actual parameter directions; the map is now the
   source of truth for the intent layer. The cursor path stays renderer-local.
7. **`lean_param`** can be `ParamBodyAngleY0` or `ParamChestAngleY`.
   `params_to_intents` maps both to `body.pitch`/`chest.pitch`; the director
   translates the configured lean param to its intent in Step 5. Step 1b makes
   `resolve_lean` include the map sign, so the existing positive raw lean
   (lean-in) becomes a negative pitch intent while the raw output is unchanged.
8. **Switch source of truth**: `config/body_actions.json` enables
   `hand_right`/`hand_left`; `body_tags.py`'s fallback defaults disable them.
   Runtime uses the config. Capabilities should report the loaded config.
9. Line counts in the brief are slightly stale (`live2d_face.py` 1,259;
   `app.py` ~3,000). No action.

---

## 8. Empirical Live2D sign verification (Step 1)

Method: load `Live2DWidget` with idle / behaviour director / body / lip-sync
disabled, pin the mood base, set one parameter to `-value` and `+value`, wait
for physics to settle (0.8 s for the weak params), and compare framebuffer
captures. Measurements are pixel displacements of the face/skin centroid, the
eye-iris centroid, the red-tie centroid, or the silhouette. Step 1b re-measured
body/chest pitch at full range using head position; neither param moves the
head on this rig, so those two signs are inferred (section 8.1). This verifies
the **Live2D map only**; the semantic layer always uses section 1.3.

| Intent | Param | Test | Observation (+ vs -) | Sign |
|---|---|---|---|---|
| `head.yaw` | `ParamAngleX` | ±15°, ±30° | face/skin centroid +9.3 px screen-right at +15; +20.4 px at +30 | `+1` |
| `head.pitch` | `ParamAngleY` | ±15° | face centroid -20.3 px (up) at +15 | `+1` |
| `head.roll` | `ParamAngleZ` | ±15°, ±30° | eye line: viewer-left eye +5.9 px down, viewer-right -4.9 px up at +15 (tilts to the viewer's left = character's right); face -27.1 px at +30 | `-1` |
| `body.yaw` | `ParamBodyAngleX0` | ±10° | tie centroid +3.3 px screen-right; face +2.8 px | `+1` |
| `body.pitch` | `ParamBodyAngleY0` | ±10° | head centroid -0.2 px at +10 (no measurable head motion); tie centroid -1.6 px up; silhouette unchanged (weak) | `-1` (inferred) |
| `body.roll` | `ParamBodyAngleZ0` | ±10° | face centroid +18.2 px screen-right; upper-body tilt +1.0 px | `+1` |
| `face.yaw` | `ParamFaceAngleX` | ±30° | physics-owned on this model, not writable | n/a |
| `face.pitch` | `ParamFaceAngleY` | ±30° | physics-owned on this model, not writable | n/a |
| `face.roll` | `ParamFaceAngleZ` | ±30° | physics-owned on this model, not writable | n/a |
| `chest.yaw` | `ParamChestAngleX` | ±10° | physics-owned on this model, not writable | n/a |
| `chest.pitch` | `ParamChestAngleY` | ±10° | physics-owned on this model, not writable | n/a |
| `shoulders.yaw` | `ParamShoulderAngleX` | ±10° | physics-owned on this model, not writable | n/a |
| `shoulders.pitch` | `ParamShoulderAngleY` | ±10° | physics-owned on this model, not writable | n/a |
| `eyes.x` | `ParamEyeBallX` | ±0.8 | both iris centroids +6.5 px screen-right at +0.8 | `+1` |
| `eyes.y` | `ParamEyeBallY` | ±0.8 | both iris centroids -1.7 px (up) at +0.8 | `+1` |
| `eye.left.open` | `ParamEyeLOpen` | 0 / 1.9 | closes / wide; 1.0 = normal | n/a |
| `eye.right.open` | `ParamEyeROpen` | 0 / 1.9 | closes / wide; 1.0 = normal | n/a |
| `eye.left.smile` | `ParamEyeLSmile` | 0 / 1 | eye smile shape | n/a |
| `eye.right.smile` | `ParamEyeRSmile` | 0 / 1 | eye smile shape | n/a |
| `mouth.open` | `ParamMouthOpenY` | 0 / 1 | closed / open | n/a |
| `mouth.smile` | `ParamMouthForm` | -1 / +1 | frown / smile; positive = smile | `+1` (identity) |
| `mouth.tongue_out` | `ParamTongueOut` | 0 / 1 | tongue out at +1 | n/a |
| `breath` | `ParamBreath` | 0 / 1 | chest/body motion | n/a |

### 8.1 Sign-convention notes

- **`ParamEyeBallX` is `+1`, not `-1`.** The model moves both irises toward
  the viewer's right when the parameter is positive. The character faces the
  viewer, so the viewer's right is the character's **left**; under the approved
  anatomical convention this is `eyes.x +`. The `live2d_moods.json` note
  "positive=left" is consistent if "left" means the character's left. It is
  "inverted" only relative to screen-left, which is not the convention used
  here. Measured shift: +6.5 px for +0.8 (both eyes).
- **`ParamEyeBallY` is `+1`.** Positive moves both irises up (measured -1.7 px
  in image coordinates for +0.8). Step 7b corrected `look:up` to
  `ParamEyeBallY = +0.3`, and Step 7c corrected `look:down` to `-0.3`, so each
  look now moves the eyes in its named direction.
- **`ParamAngleZ` is `-1`.** Positive tilts the head toward the viewer's left
  (the character's right), so the semantic "toward the character's left
  shoulder" needs a negative parameter. The mood note "positive=lean right" is
  consistent if "right" means the character's right.
- **`ParamMouthForm` runtime range is `-1..1`, not `-2..1`.** `live2d-py`
  clamps a written `-2.0` to `-1.0` (verified by read-back). Step 1b made
  `mouth.smile` an identity map, so the pure map no longer emits `-2` and
  existing mood values (-0.8, -0.5, ...) round-trip exactly.
- **`body.pitch` is `-1` (inferred).** At ±10 the head centroid moved by at
  most 0.2 px; this Live2D rig does not drive the head from that torso/physics
  param, so head-position verification is impossible here. The existing lean
  contract is positive raw = leaning in/forward; under `pitch +` =
  chin-up/rotate-back that is a negative pitch intent. `resolve_lean` divides
  the configured raw sign by the map sign, so existing raw lean values (and
  therefore Live2D behaviour) are unchanged. `chest.pitch` is physics-owned and
  excluded from writable intents (Step 3b).
- **Physics-owned entries** (`face.*`, `chest.*`, `shoulders.*`) are not
  writable through `set_intents()` on this model; the map keeps their earlier
  placeholder signs for round-trip tests only. Re-check against the VRM in
  Phase 2.
- **`shoulders.yaw`** was weak before Step 3b (1.7-1.9 px leftward shift of the
  tie/silhouette for +10); it is now physics-owned and excluded from writable
  intents.
- **Eye-open range**: the semantic max is `1.9` (decision); the model runtime
  max is `2.0`. We follow the semantic clamp; `1.9` is the widest expression
  currently used.

---

## 9. Known issues for Step 7

- **Resolved in Step 7:** `apply_body_actions()` actions now carry `intents`
  (`raw.<Param>` where needed) and expression names; the widget still accepts
  legacy `"params"` for old callers.
- **Resolved in Step 7b/7c:** `look:up` uses `+ParamEyeBallY` and `look:down`
  uses `-ParamEyeBallY` (eyes move in the named direction), and `wink:left/right`
  are anatomical (the character's left/right), matching the intent vocabulary
  and VRM `blinkLeft` / `blinkRight`.

---

## 10. Step 3 map fallback (implemented)

When wiring the map into `Live2DWidget`, a missing or invalid
`config/avatar_maps/live2d.json` must log an error and fall back to a built-in
default map, **not raise**. The built-in map must match the committed config
(including the signs in section 8) so a missing or corrupt file cannot silently
change Live2D behaviour.

Implemented as `avatar.live2d_map.builtin_map()` plus
`Live2DWidget._load_avatar_map()`; `test_builtin_fallback_map_matches_committed_config`
pins the two maps together.

---

## 10b. Step 8 config compatibility (implemented)

- `config/avatar.json` is **not committed**. It is created on the first write
  (frame editor, framing save, etc.), so an existing `config/live2d.json`
  always supplies the initial settings on older installs. The committed
  template is `config/avatar.example.json`.
- `src/avatar/config.py` is the only module that knows the flat legacy keys.
  `load_avatar_config()` returns the nested schema
  (`version`, `renderer`, `model`, `common`, `live2d`, `vrm`) whether the
  source is nested `avatar.json` or flat `live2d.json`; `write_avatar_config()`
  always writes the nested shape and never touches `live2d.json`.
- The running pet's frame watcher tracks both files, tolerates neither existing
  yet, and adopts a nested frame as soon as the first `avatar.json` write
  appears. The legacy file stays byte-identical.
- `tools/build_release.py` excludes the user's `avatar.json`, ships
  `avatar.example.json`, and writes a fresh sprite-mode config only for
  no-model builds.

---

## 11. Phase 2 notes

- **Drag physics is Live2D renderer-internal, intentionally not migrated.**
  It is an additive post-`Update()` overlay on native physics outputs, not part
  of the intent contract. The VRM renderer should use spring bones + root
  inertia instead. The widget golden test pins the Step 2 additive writes,
  including hard drags beyond the intent ranges.

---

## 12. Step 12 VRM intent signs on MIMI2 (measured)

`tests/test_vrm_intent_signs.py` loads MIMI2 through the real page, sends the
same `rest_pose` and mapped `set_intents` commands as `VrmRenderer`, waits for
real animation frames, and reads:

- normalized-bone world positions (`head`, `neck`, `chest`, `upperChest`,
  `spine`, shoulders, hands),
- the head forward vector (`head` world quaternion × `(0,0,1)`),
- the head up vector (`head` world quaternion × `(0,1,0)`),
- `vrm.lookAt.getLookAtWorldDirection()`,
- `vrm.expressionManager.getValue()`.

Character axes: **+X is the character's left** (left hand is at +X), **+Y is
up**, and the model faces +Z.  The test passes at ± values and verifies the
sign flips; the table is the measured signed component, not a screenshot
judgement.

| Intent | Probe | + value | measured + | − value | measured − | Map result |
|---|---|---:|---:|---:|---:|---|
| `head.yaw` | head forward X | +20° | **+0.342020** | −20° | **−0.342020** | head/neck Y, sign +1, split 0.65/0.35 |
| `head.pitch` | head forward Y | +20° | **+0.342020** | −20° | **−0.342020** | head/neck X, sign −1, split 0.65/0.35 |
| `head.roll` | head up X | +20° | **+0.342020** | −20° | **−0.342020** | head/neck Z, sign −1, split 0.65/0.35 |
| `body.yaw` | head forward X | +8° | **+0.139173** | −8° | **−0.139173** | spine Y, sign +1 |
| `body.pitch` | head forward Y | +8° | **+0.139173** | −8° | **−0.139173** | spine X, sign −1 |
| `body.roll` | head up X | +8° | **+0.139173** | −8° | **−0.139173** | spine Z, sign −1 |
| `chest.yaw` | head forward X | +8° | **+0.139173** | −8° | **−0.139173** | chest/upperChest Y, sign +1, split 0.60/0.40 |
| `chest.pitch` | head forward Y | +8° | **+0.139173** | −8° | **−0.139173** | chest/upperChest X, sign −1, split 0.60/0.40 |
| `eyes.x` | lookAt direction X | +0.8 | **+0.406737** | −0.8 | **−0.406737** | lookAt yaw, sign +1, normalized ×30° |
| `eyes.y` | lookAt direction Y | +0.8 | **+0.406737** | −0.8 | **−0.406737** | lookAt pitch, sign −1, normalized ×30° |
| `shoulders.yaw` | hand world Z | +10° | left **−0.070590**, right **+0.017938** | −10° | left **+0.017938**, right **−0.070590** | left/rightShoulder Y, sign +1 |
| `shoulders.pitch` | hand world Z | +10° | both **−0.105351** | −10° | both **+0.052699** | left/rightShoulder X, sign +1 |
| `breath` | head forward Y | 0.0 | **−0.026177** | 1.0 | **+0.026177** | upperChest X, sign −1, centre 0.5, scale 3° |

Expression and blink measurements:

| Intent | Input | Measured result |
|---|---|---|
| `eye.left.open` | `1.0` → `0.2` | `blinkLeft` **0.0 → 0.8** (inverted, clamped) |
| `eye.right.open` | `1.0` → `0.2` | `blinkRight` **0.0 → 0.8** (inverted, clamped) |
| `mouth.open` | `0.0` → `0.8` | `aa` **0.0 → 0.8** |
| `mouth.smile` | `+1.0` | `happy` **1.0**, `sad` **0.0** |
| `mouth.smile` | `−0.6` | `happy` **0.0**, `sad` **0.3** (negative half-weight) |

The rest-pose + intent composition was checked separately: after `head.yaw =
+20°` the head forward X stayed **+0.342020** through **30** more
`vrm.update(1/60)` calls (zero drift), and the left hand stayed at
**y = +0.994805 m**, so the A-pose rest rotations were still applied.

Three-vrm 3.6.1 in this checkout has no `autoBlink` property.  The page still
sets `expressionManager.autoBlink` (or `vrm.autoBlink.enabled`) when a future
three-vrm exposes one, and tracks the state as `window.vrmAutoBlinkEnabled`:
it is **false only while an `eye.*.open` intent is present** and returns to
**true** on the next pose without blink intents.  Step 12b's blink layer now
supplies those intents every tick.

Capabilities now report only the intersection of the map and the loaded
model's real targets (bones, expressions, lookAt), not the full map vocabulary.
Before the `loaded` event the set is empty.  Step 14 maps the app's mood
vocabulary onto the VRM presets in `config/vrm_moods.json`.

## 13. Step 12b animation loop and hit-test bounds

`VrmRenderer` owns a `QTimer` at the configured FPS.  On each tick it builds
one frame in this order and sends exactly one `set_intents` command:

1. **Director + blink** - `BehaviorDirector.update(dt, BehaviorState)` supplies
   additive head/body/eye drift, the breath override, and blink openness.
   Liveliness, idle, speaking, mood, and the motion budget come from the same
   config/state as Live2D.  `BlinkController` drives `eye.left.open` /
   `eye.right.open`, which the map inverts onto `blinkLeft` / `blinkRight`.
2. **Timed body actions** - look/gesture/wink intents from
   `body_actions.json` are applied with Live2D's 0.12 s fade envelope
   (`min(1, elapsed/0.12, remaining/0.12)`) and their configured duration
   (clamped to at least 0.2 s).  A wink suppresses that eye's blink and sets
   its openness to 0 for the wink duration.  Touch gestures call
   `BehaviorDirector.touch_gesture()`.
3. **Lip sync** - `LipSyncTracker` indexes the stored envelope at
   `(now - note_speech_start) * 1000 + lip_sync_offset_ms`, and its smoothed
   value drives `mouth.open`.  Mood expression weights come from a separate
   crossfaded layer and are composed per expression, never overwritten by the
   mouth.  The mouth closes once the envelope ends.  While speaking with no
   envelope (or with lip sync off), the fallback picks a uniform 0.5..0.92
   target every 75 ms and eases it with Live2D's 0.30 attack / 0.08 release
   alphas.
4. **Cursor gaze** - `feed_cursor()` only stores a normalized target; each
   tick eases it with `1 - exp(-10*dt)` (the Live2D formula) and adds the same
   scales as `_tick_cursor`: `head.yaw = x*12`, `head.pitch = y*10`,
   `eyes.x = x*0.5`, `eyes.y = y*0.5`.

`VrmMap.intents_to_pose()` clamps every semantic value to its documented range
before translating it, so the composition can never exceed the intent limits.

Historically `hit_test()` used a screen-space bounding box as the first
silhouette step.  The page recomputed every `SkinnedMesh` bounding box from
the current skeleton, unioned them in world space, projected the corners, and
sent `model_bounds` after load/resize/rest-pose and in each `frame_info`
heartbeat.  This was the Step 12b silhouette test; **Step 15 replaced the click
test with a bone-mapped raycast** (section 17).  **Step 15b** caches the
precise box once per load/rest-pose change, re-projects only the eight corners
during orbit/resize, and removed the heartbeat recompute (section 17b).

Measured on MIMI2 at 800x1000: before the rest pose the box is **1.488984 m**
wide in world space (**530.05 px** on screen).  The SkinnedMesh cache remains
**1.488984 m** in the same JS task immediately after the rest pose (the stale
case), then the recomputed box is **0.717767 m** (**255.51 px**) on the next
animation frame.  The rest pose narrows the T-pose arms from ±0.744 m to
±0.359 m.

Tests: `tests/test_vrm_animation.py` uses a fake clock and fake widget to
assert one command per tick, idle drift, blink peaks, mouth tracking and
closing, mouth-flap fallback, a wink holding one eye closed while the other
blinks, lip-sync offset timing, a touch gesture reaching the next frame,
director-off removing drift but keeping blinks, a timed nod returning to rest,
bounds-based hit-testing, and FPS interval changes.  The Live2D golden tests
are unchanged.

## 14. Step 12c: input, idle gain, 3D look, and view orbit

### Mouse input

`VrmWidget`, its `focusProxy()`, and all child `QWidget`s set
`WA_TransparentForMouseEvents` (also after the page loads and on show).  The
web view therefore no longer swallows mouse events: `Pet` receives hover,
press/move/release, wheel, double-click, drag, and touch-zone events exactly as
it does with Live2D.  `tests/test_vrm_input_transparency.py` checks the parent's
`childAt(face centre)` is not the web view and that the proxy/children carry
the attribute.

`VrmRenderer` additionally polls the global cursor every tick when
`common.cursor_follow` is true (default).  It maps `QCursor.pos()` through
`widget.mapFromGlobal`, normalises the offset by half the screen size, clamps to
-1..1, and feeds the existing eased gaze path.  This is what makes her follow
the cursor anywhere on screen, not only during a left-drag.  Tests inject a
fake cursor provider.

### Idle gain

`vrm.json` now carries `idle_gain` per intent group.  The renderer applies it
only to the director's idle frame (not cursor, body actions, or lip sync):

| Group | Gain | What it scales |
|---|---:|---|
| head | 60 | `head.yaw/pitch/roll` |
| body | 6 | `body.yaw/pitch/roll` |
| chest | 6 | `chest.yaw/pitch` |
| breath | 20 | breath deviation from its 0.5 centre |

Measured with the real `BehaviorState` defaults, liveliness 0.7, 30 s:

| Target | Before gain | After gain | Target range |
|---|---:|---:|---|
| head bone | 0.027° | **1.639°** | 1-3° |
| neck bone | 0.015° | **0.883°** | (head split) |
| spine bone | 0.145° | **0.867°** | 0.5-1.5° |
| chest bone | 0.000° | **0.000°** | (director writes no chest intent) |
| upperChest breath | 0.038° | **0.755°** | 0.5-1° |

### 3D look and view

- The camera re-frames from the fresh rest-pose bounds, not the T-pose box.
- Hemisphere ambient is 0.9 (was 2.2), the key light is stronger from the
  upper-left-front, and a rim/back light was added.
- The loaded event reports **21 MToon materials** and no other material types
  for MIMI2.
- Default camera: yaw 11°, pitch 3°, FOV 38°, all under `vrm.camera` in
  `avatar.json`.
- `set_view {yaw,pitch,zoom}` orbits the camera around the model centre.
  Alt/Shift-drag orbits (pitch clamped -35..50), the wheel zooms (0.45..2.2),
  and the tray View submenu offers Front/Left/Back/Right/Reset plus a
  Turntable toggle (20°/s).  The last view persists in `pet_state.json`.

`tests/test_vrm_view_screenshots.py` (slow) renders yaw 0/90/180/270 and
asserts the four images differ.  The saved views are in
`READMES/step12c_views/`.

## 15. Step 13: real capabilities and licence meta on MIMI2

`web/vrm/avatar.js` now reports the loaded file itself:

| Field | MIMI2 value |
|---|---|
| `vrmVersion` | `1` |
| humanoid bones | full VRM 1.0 set including head, neck, eyes, chest, upperChest, spine, hips, arms, and legs |
| expressions | 14 presets: happy, angry, sad, relaxed, surprised, aa, ih, ou, ee, oh, blink, blinkLeft, blinkRight, neutral |
| custom expressions | none (no `Fcl_*` names in this file) |
| lookAt | present |
| spring bones | 119 |
| height | 1.84 m |
| materials | 21 MToon, 0 other |
| licence | author BORI; `personalNonProfit`; redistribution false; modification `prohibited`; credit `required`; excessively violent false; excessively sexual true |

`capabilities_from_loaded()` turns that into `Capabilities`: intents are
narrowed to existing bone/expression/lookAt targets, `raw_params` is empty, and
`supports_motion_files` is false.  The licence summary lives in
`caps.meta["license"]` and is logged by the renderer on load.

`body_actions.json` gives every fx action explicit alternatives:

- native Live2D intents (for example `raw.ParamSwitch2`) or the Live2D
  expression key, and
- VRM expression aliases such as `Fcl_ALL_Blush` and `Fcl_ALL_Tears`.

`action_available()` treats those as alternatives.  MIMI2 has no fx
expressions, so its BODY prompt has `effect marker (one of): (none enabled)`
while keeping look left/right/up/down and gesture nod/shake/tilt/wink.  The
real-file check is `tests/test_vrm_capabilities_real.py` (slow, skipped when
MIMI2.vrm or Chromium is absent).

## 16. Step 14: Evelyn moods, crossfade, and intent composition

`config/vrm_moods.json` owns the mood vocabulary.  Its names are exactly the
canonical names in `config/live2d_moods.json` / `config/emotions.yaml`:

`idle`, `joyful`, `excited`, `embarrassed`, `sad`, `angry`, `surprised`,
`curious`, `relaxed`, `love`, `aroused`.

Each entry has VRM preset weights (only `happy`, `sad`, `angry`, `relaxed`,
`surprised`, or `neutral`) and optional non-eye intents (head/body/chest/
shoulder offsets or `mouth.smile`).  MIMI2 has every preset used and no custom
`Fcl_*` expressions, so no mood depends on a non-existent target.

`avatar/vrm_moods.py` validates the file, filters moods by the expressions the
loaded model reports, and crossfades two independent layers with Live2D's
`alpha = 1 - exp(-4.9*dt)`:

- mood expression weights, and
- mood intent offsets.

`avatar/vrm_map.py` accumulates signed intent contributions and composes

`final[name] = clamp(mood_weight[name] + intent_weight[name], 0, 1)`

once per expression.  A zero `mouth.smile` leaves a joyful mood's `happy: 0.8`
unchanged; `mouth.smile = -0.5` contributes `happy: -0.5` and `sad: +0.25`, so
happy drops to 0.3 while sad stays at 0.25.  Blink, `mouth.open`, gestures, and
cursor gaze are separate intents and keep working during a mood.  The final sum
is always clamped, so sad can never exceed 1.

`Capabilities.moods` is Evelyn's filtered vocabulary, the VRM BODY prompt lists
those moods again, and `reload_emotions()` re-reads the file without a restart.
Tests include a five-tick command-stream golden, the three required
composition cases, a reload test, and prompt/capability checks.  The Live2D
goldens are unchanged.

## 17. Step 15: validated user models, profiles, auto-calibration, and hot-swap

`avatar/vrm_models.py` is the standard-library-only trust boundary.  It
validates a dropped/selected file before any renderer sees it:

1. a regular `.vrm`, non-empty, at most **200 MB**;
2. `glTF` magic and version 2, with a readable JSON chunk;
3. a `VRM` or `VRMC_vrm` extension.

Only the GLB header and JSON chunk are read; the binary payload is skipped and
nothing from the file is executed.  Failures raise `VrmValidationError` with a
stable code (`bad_magic`, `missing_vrm_extension`, `too_large`, ...) and the app
shows the message in a bubble.

Accepted files enter the local library as `characters/vrm/<sha1>.vrm`, with
`<sha1>.profile.json` beside them.  Both are gitignored user state, so user
models do not need Git LFS.  Recent paths are stored separately in
`state/vrm_recent.json`; the last successfully loaded model is written to
`config/avatar.json`.

First-load calibration comes from normalized `head` and `hips` world Y.  The
page saves framing (`top`, `bottom`, `center_x`, `center_z`, base distance),
bone Y values, and the zone map into the profile, then reapplies framing on
later loads and rest-pose/FOV updates.  Touch zones use a WebGL raycast:
mesh hit point -> nearest humanoid bone -> `head`, `face`, or `shoulders`.
Eye bones map to head, torso bones to face, and shoulder/arm bones to
shoulders.  `VrmRenderer` caches the asynchronous hit result near the cursor,
so `hit_test` and mouse routing stay synchronous and never block on WebGL.

Hot-swap keeps the old page model visible, loads the validated copy with its
profile and rest pose, clears cached capabilities/body actions/hits, and invokes
`PetCompanion.reload_body_actions(new_caps)` so both the BODY prompt and mood
vocabulary match the new model.  The first load of a profile shows author,
allowed uses, redistribution/modification, credit requirement, and
violent/sexual flags; later loads do not repeat it.  The app, drop target,
tray actions, renderer, and page all remain alive throughout.

Tests: pure validator failures, import/hash/profile/recent round-trips,
fake-widget swap plus prompt/mood rebuild, throttled raycast-hit caching, and a
slow Playwright MIMI2 test for head/face/shoulder raycast zones (skipped with a
reason when MIMI2 or Chromium is absent).

## 17b. Step 15b: VRM performance and stability

`EVELYN_VRM_PERF=1` or tray **View > Show performance** enables page counters:
load phases, per-frame `applyPoseFrame` / `vrm.update` / render ms, bounds and
raycast calls/ms, commands/s by type, long-task max, GL renderer, DPR, canvas
CSS/pixel sizes, and FPS.

Measured on the development machine (Intel Graphics, ANGLE/D3D11, 800x900,
DPR 1.05, 20 shader programs):

- Swap time-to-visible: **3389 ms before -> 1417 ms after**.  The final load
  phase breakdown was fetch/parse 538 ms, rest pose + framing 156 ms, shader
  compile 718 ms.  The old model is visible throughout.
- Orbit, wheel zoom, resize-drag, and hover: **60 FPS**, `max_long_task_ms`
  0, `bounds_recomputes` 0.  Hover produced one cheap raycast per ~2 s; full
  mesh raycasts are click-only.
- The first load still compiles the MToon shader set for the first time
  (~2.5 s compile on this machine); subsequent swaps reuse the warmed driver
  cache.

Fixes: cached precise bounds; debounced resize and hover probes; cheap
bone/bounds hit test with stale hits never rejecting; configurable pixel ratio
and antialias; shader pre-compile while the old model is visible; rest pose
applied before `scene.add`; rest pose preserved across swaps; camera framed
from posed bounds; worker-thread imports for large files; coalesced orbit
views; and unchanged intent frames skipped.

The slow `tests/test_vrm_swap_numeric.py` asserts the first visible frame after
a swap is rest-posed (arms down) and stays within 1e-4 m for 30 frames.  The old
path rendered the new model before Python's post-`loaded` rest-pose command, so
its first frame was a T-pose.

## 17c. Step 16: VRMA animation clips

`@pixiv/three-vrm-animation` 3.6.1 is vendored beside three-vrm.  Its
`VRMAnimationLoaderPlugin` parses `.vrma` files and `createVRMAnimationClip`
maps them onto the loaded model's normalized humanoid, skipping bones the model
does not have.

`assets/animations/manifest.json` lists six original CC0-1.0 clips authored by
`tools/make_vrma_clips.py`: `idle_a`, `idle_b`, `wave`, `nod`, `shake`, `tilt`.
`avatar/vrm_animations.py` rejects missing files, path escapes, duplicate names,
and licences outside the redistribution allow-list.

`VrmRenderer.play_motion(name, loops)` sends `play_clip` and returns True for a
manifest clip; `loops=0` is infinite.  `motion_names()` returns the manifest
names, and `clip_finished` clears `motion_is_playing()`.  The page uses an
`AnimationMixer` with 0.25 s crossfades.  Frame order is rest pose -> clip ->
additive director intents -> `vrm.update(dt)`, so procedural moods, blinks,
lip sync, gaze, and gestures stay on top.

Gesture tags matching a clip/tag use the clip; other tags keep the procedural
path.  The Live2D `scene1` hotkey remains Live2D-only.  Mixamo FBX retargeting
is a follow-up because the vendored animation library imports VRMA only.

## 17d. Step 16b: idle VRMA scheduler

While idle, `VrmRenderer` plays a random clip tagged `idle` every 12-30 s.
`vrm.idle_clips_enabled`, `vrm.idle_clip_min_s`, and `vrm.idle_clip_max_s`
configure it.  It requires a loaded model, idle enabled, liveliness > 0, and no
speech/body action/other clip.  The previous idle clip is never repeated
immediately.  Speech start, touch, body actions, and `set_idle_enabled(False)`
interrupt it.  Fake-clock tests cover each rule.

## 18. Roadmap - Phase 3: Studio window (not started)

A tray-launched **Studio window** starts Phase 3.  It is an editor built on the
existing `web/vrm` page and the current intent/command layers, not a second
renderer.

Planned scope:

- Pose and bone editing, with mirroring and pose JSON import/export.
- Animation timeline with VRMA clips.
- Expression sliders, blink and look-at controls.
- Backgrounds, lighting, wind, camera, output settings, and screenshot capture.
- Video export in a later step.
- Clip-licence recording.

This entry is a roadmap note only.  No Studio implementation has started.
