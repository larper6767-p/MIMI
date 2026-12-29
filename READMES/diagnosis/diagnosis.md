# MIMI2 Animation & Expression Diagnosis (Step 16f Regressions)

Date: 2026-12-29  
Model tested: `characters/MIMI2.vrm` (VRM `1.0`, 54 humanoid bones, 14 expressions)  
Repo branch: `feature/panel-lighting-controls` (`2c978e3`)  
Status: **Resolved (Steps 1–3 complete)** — expression ownership/caps, `+Z` forward / local-`Y` elbow / twist symmetry fix, pose/gesture audit, regression tests, and visual evidence regenerated.

---

## Layout Note (Assumptions vs Actual Repo)

Everything in the diagnostic request maps cleanly to the repo, with two helpful clarifications:

- **Runtime renderer**: `web/vrm/avatar.js` (hosted in PySide6 via `src/avatar/vrm_widget.py` and driven by `src/avatar/vrm_renderer.py`).
- **Studio renderer & pose engine**: `web/studio/studio.js`, `web/studio/pose_engine.js`, and Python twin `src/avatar/body_spec.py`.
- **Gesture timelines**: `assets/poses/gestures/*.json` (separate from starter poses under `assets/poses/*.json`).
- **No `manual_face` / `expression_override` latch flag exists** in the codebase; instead, `avatar.js` tracks `activeIntentExpressions` for the intent stream, and `normalizeExpressionOverrides()` only normalizes VRM's static `overrideBlink`/`overrideMouth` flags (all already `"none"` on MIMI2).
- **No runtime collision guard exists** — collision guard in Studio (`web/studio/studio.js:584`) is display-only (badge) and never clamps or overwrites bones.
- **No `aa=1.0` or `blink=1.0` is authored in Step 16f gesture files** — `aa` is `0.00` throughout every clip. The giant mouth and closed eyes come from `happy` (`Fcl_ALL_Joy`) and `surprised` (`Fcl_ALL_Surprised`).

---

## 1. Bug Checklist & Root Causes

| # | Symptom / Hypothesis | Status | Root Cause (`file:line`) |
|---|---|---|---|
| 1 | **Sticky / broken face state** (never returns to neutral) | **❌ Confirmed (P0)** | `web/vrm/avatar.js:2414-2422` (`applyPoseOverrides`) **adds** `weight * poseWeight` onto `manager.getValue(name)` every frame without ever clearing pose-owned expressions or adding them to `activeIntentExpressions`. `applyLookAtAndExpressions(true)` (`avatar.js:1989-2005`) only clears `activeIntentExpressions`. Neither `stopPose()` (`avatar.js:2305-2326`), fade-out completion (`avatar.js:2382-2388`), nor `clearModelState()` (`avatar.js:1555-1561`) zeroes pose-written expressions. Worse: `applyAnimatedFrame()` (`avatar.js:2478`) calls `applyLookAtAndExpressions(false)` during VRMA clips (e.g. idle clips), so even `activeIntentExpressions` is not cleared. |
| 1b | **Bonus leak: `fx` actions ignore `duration`** | **❌ Confirmed (latent on user VRMs)** | `src/avatar/vrm_renderer.py:2159-2173` (`_apply_fx_action`) calls `self._widget.set_expression(name, weight=1.0)` with no timer/clear path, ignoring `duration` in `config/body_actions.json:46-140`. Does not affect MIMI2 (no custom `Fcl_ALL_Blush` etc.) but will leak on models that have them. |
| 2 | **Mouth too big / "aa extreme"** | **❌ Confirmed (cause is `happy`/`surprised`, NOT `aa`)** | `aa` is `0.00` on every frame of every Step 16f clip. MIMI2's combined morphs are huge: `happy` (`Fcl_ALL_Joy`) has `mouth/u = 1.6536` and `surprised` (`Fcl_ALL_Surprised`) has `mouth/u = 1.5510` (measured via `expression_conflicts.js`). Combined with Bug #1 ratcheting both to `1.0`, `cheer` reaches **`eff_mouth_open = 3.205`** (`3.246` with leaked `relaxed`). `applyPoseOverrides` bypasses Step 16i `face_safe_weights()`. |
| 3 | **Eyes closed where they shouldn't be** | **❌ Confirmed (two causes: leak + morph)** | `blink` is `0.00` on every frame. MIMI2's `happy` (`Fcl_ALL_Joy`) has **`eye/u = 0.6261`** (62.6% closed at `happy=1.0`) and `relaxed` (`Fcl_ALL_Fun`) has `eye/u = 0.1084`. Because Bug #1 ratchets `happy` (even `talking_1`'s authored `0.15`!) to `1.0`, eyes stay closed/squinted across clips and forever after playback. |
| 4 | **Hands behind the model / elbows fold backward** | **❌ Confirmed (P0, BOTH Studio & Runtime)** | `config/body_spec.json:4` documents the **wrong forward axis** (`"arm forward + swings it toward the camera side (-Z world)"`). Proven on MIMI2: `leftEye.z - head.z = +0.0232 m` with camera at `z = +2.6`, so the character faces **`+Z`**. Therefore `leftArm.forward` (`config/body_spec.json:102`) and `rightArm.forward` (`config/body_spec.json:111`) have inverted `sign: 1.0` instead of `sign: -1.0`. Every positive `arm.forward` swings the arm **backward** behind the spine (`handZ-chestZ = -0.491 m` at `+90°`). |
| 4b | **Elbow bend axis bends sideways/down instead of forward** | **⚠️ Confirmed** | `config/body_spec.json:119,126` maps `leftForearm.bend` / `rightForearm.bend` to **`axis: "z"`** (`-1/+1`), which rotates purely in the flat XY plane (`hand dZ = 0.0000 m` from rest) and droops straight down when the arm is raised sideways. Measured on MIMI2, anatomical forward flexion is **`axis: "y"`** (`leftLowerArm.y -90°` → `dZ = +0.2291 m`; `rightLowerArm.y +90°` → `dZ = +0.2291 m`). |
| 5 | **`wave` upper arm missing / only forearm moves** | **✅ Ruled out as missing keyframe/lookup; ⚠️ visual cause confirmed** | `wave.json` keyframes `rightArm.raise: 58° → 96°`. Runtime has both `leftUpperArm` and `rightUpperArm` (`hasUpperArm: {left:true, right:true}`) and applies the full `-96°` Z delta with `0.00°` rest error. It looks awkward because `rightArm.forward` tilts it **backward** (`handZ-chestZ = -0.104 m` at key 2) and `rightForearm.bend` rotates about `Z` (drooping the hand down instead of folding up), partially obscured by MIMI2's wide red sleeve. |
| 6 | **Step 16f `0.0s (rest)` contaminated** | **❌ Confirmed (capture-order artifact + real runtime latch)** | `READMES/step16f/REPORT.md:132-137` rendered all 6 clips on one reused page in order `talking_1 → wave → shrug → think → cheer → hug`. Replaying that exact order reproduced the exact cumulative leak (`0 → happy:0.94 → happy:1.0 → happy+relaxed+surprised → 3.246 mouth_open`). Fresh-instance `0.0s` frames are completely clean (`exprs={}`, `effEyeC=0.00`, `effMth=0.00`), yet still latch to `1.0` after playback ends. |
| 7 | **Studio vs Runtime pose discrepancy** | **✅ Ruled out for bone transforms; ❌ Confirmed for expression clearing** | For identical JSON keys, **Studio and Runtime produce identical bone rotations and world positions** (`0.00°` / `0.0000 m` diff across all 4 calibration poses and all 4 clip comparisons). Studio only looks cleaner on the face because `web/studio/studio.js:571-576` zeroes **all** expressions every frame before applying the pose, preventing Bug #1's ratchet/leak. |

---

## 2. MIMI2 VRM Blendshape Inventory & Safe Profile

Measured directly in Chromium from `characters/MIMI2.vrm` (`vrmVersion = "1"`, `overrideBlink/Mouth/LookAt = "none"` on all 14 expressions):

| Expression | Morph Target | `override` (B/M/L) | `eye/u` (blink=1.0) | `mouth/u` (aa=1.0) | Recommended Safe Max (idle / gesture) |
|---|---|---|---|---|---|
| `happy` | `Fcl_ALL_Joy` | none/none/none | **0.6261** | **1.6536** | **0.20–0.25** (keeps eyes ≥84% open & mouth ≤0.41; or `0.15` for cheer with no `surprised`) |
| `angry` | `Fcl_ALL_Angry` | none/none/none | 0.1295 | 0.0000 | 0.80 |
| `sad` | `Fcl_ALL_Sorrow` | none/none/none | 0.1922 | 0.6425 | 0.45 |
| `relaxed` | `Fcl_ALL_Fun` | none/none/none | 0.1084 | 0.0413 | 0.60–0.80 |
| `surprised` | `Fcl_ALL_Surprised` | none/none/none | 0.0000 | **1.5510** | **0.20** (keeps mouth ≤0.31) |
| `aa` | `Fcl_MTH_A` | none/none/none | 0.0000 | 1.0000 | **0.35** (speech `mouth_max` currently 0.55) |
| `ih` | `Fcl_MTH_I` | none/none/none | 0.0000 | 0.1974 | 0.55 (sum clamped) |
| `ou` | `Fcl_MTH_U` | none/none/none | 0.0000 | 0.3194 | 0.55 (sum clamped) |
| `ee` | `Fcl_MTH_E` | none/none/none | 0.0000 | 0.5067 | 0.50 (sum clamped) |
| `oh` | `Fcl_MTH_O` | none/none/none | 0.0000 | **1.4047** | 0.25 (sum clamped) |
| `blink` | `Fcl_EYE_Close` | none/none/none | 1.0000 | 0.0001 | 1.00 (reflex only) |
| `blinkLeft` | `Fcl_EYE_Close_L` | none/none/none | 0.5026 | 0.0000 | 1.00 (wink only) |
| `blinkRight` | `Fcl_EYE_Close_R` | none/none/none | 0.5026 | 0.0000 | 1.00 (wink only) |
| `neutral` | `Fcl_ALL_Neutral` | none/none/none | 0.0000 | 0.0008 | 1.00 |

---

## 3. Annotated Fresh-Instance Contact Sheets (7 Frames + Post-Idle +1s)

Each clip was rendered on a **brand-new Chromium context** with `0.00s` captured *before* playback, frames at `20/40/60/80/100%`, and a 7th frame captured **1 second after returning to idle**. Red ellipse = eyes, orange ellipse = mouth, blue circle = left hand, magenta circle = right hand, `F`/`B` = meters in front/behind chest (`handZ - chestZ`).

### `talking_1` (clean start → ratchets `happy: 0.15` to `1.00`, hand `-0.288 m` behind chest)
![talking_1 diagnostic strip](talking_1_diag_strip.png)

### `wave` (clean start → ratchets `happy: 0.80` to `1.00`, upper arm lifts `-96°`, hand tilts back `-0.104 m`)
![wave diagnostic strip](wave_diag_strip.png)

### `shrug` (clean start → ratchets `relaxed: 1.00, surprised: 1.00`, both hands `-0.213 m` behind chest)
![shrug diagnostic strip](shrug_diag_strip.png)

### `think` (clean start → ratchets `relaxed: 1.00`, right hand `-0.233 m` behind chest)
![think diagnostic strip](think_diag_strip.png)

### `cheer` (clean start → ratchets `happy: 1.00, surprised: 1.00`, `effMth = 3.20` permanently stuck!)
![cheer diagnostic strip](cheer_diag_strip.png)

### `hug` (clean start → ratchets `happy: 1.00, relaxed: 1.00`, `effEyeC = 0.73`, hands `-0.165 / -0.259 m` behind)
![hug diagnostic strip](hug_diag_strip.png)

---

## 4. Runtime Skeleton Debug Views (`wave` and `think`)

Side view (`yaw = -90°`) unambiguously shows the chest/face pointing **right (`+Z`)** while the right arm swings **left (`-Z`, behind the spine)**.

### `wave` (keyframe 2: `rightArm.raise=58, forward=18, bend=26`)
![wave runtime skeleton debug](debug_runtime_wave.png)

### `think` (keyframe 2: `rightArm.raise=55, forward=60, bend=130`)
![think runtime skeleton debug](debug_runtime_think.png)

---

## 5. Studio vs Runtime Side-by-Side (Identical JSON Key 2)

Every pair proves bone transforms match identically (`0.0000 m` diff), while Runtime ratchets expressions to `1.0` and Studio resets all expressions every frame:

![Studio vs Runtime wave](compare_studio_runtime_wave.png)
![Studio vs Runtime think](compare_studio_runtime_think.png)
![Studio vs Runtime hug](compare_studio_runtime_hug.png)
![Studio vs Runtime shrug](compare_studio_runtime_shrug.png)

---

## 6. Calibration Poses (2×2 Grid: Studio vs Runtime, L and R)

### (a) Arm forward 90°, elbow 0° — swings **STRAIGHT BACKWARD** (`handZ - chestZ = -0.4905 m`)
![Calibration A](calib_a_forward90.png)

### (b) Hand to chin (forward 45°, elbow bend 90°) — folds **BEHIND BACK** (`handZ - chestZ = -0.2521 m`)
![Calibration B](calib_b_chin.png)

### (c) Arm out to side 90° (L & R match identically, `handZ - chestZ = -0.0475 m`)
![Calibration C](calib_c_side90.png)

### (d) Mirror test L→R (`raise 60, forward 30, bend 70` — symmetric, both backward `-0.173 m`, forearm droops in XY plane)
![Calibration D](calib_d_mirror.png)

### Raw Normalized Bone Axis Probes (Proving True MIMI2 Signs)

| Probe | `elbow dXYZ (m)` | `hand dXYZ (m)` | `handZ - chestZ (m)` | Effect |
|---|---|---|---|---|
| Rest (`L.z=-65°, R.z=+65°`) | `(0,0,0)` | `(0,0,0)` | `-0.0475` | Neutral A-pose |
| `leftEye - head` | — | — | `Δz = +0.0232` | **Proves character faces `+Z`** |
| `leftUpperArm.x +60°` | `(0, +0.111, -0.192)` | `(0, +0.221, -0.384)` | **-0.4311** | **Backward** (current wrong sign!) |
| `leftUpperArm.x -60°` | `(0, +0.111, +0.192)` | `(0, +0.222, +0.384)` | **+0.3360** | **Forward** ✅ |
| `rightUpperArm.x +60°` | `(0, +0.111, -0.192)` | `(0, +0.221, -0.384)` | **-0.4311** | **Backward** (current wrong sign!) |
| `rightUpperArm.x -60°` | `(0, +0.111, +0.192)` | `(0, +0.222, +0.384)` | **+0.3360** | **Forward** ✅ |
| `leftLowerArm.z -90°` | `(0,0,0)` | `(-0.289, +0.154, 0.000)` | `-0.0475` | Flat XY swing (0 forward) |
| `leftLowerArm.y -90°` | `(0,0,0)` | `(-0.097, +0.208, +0.229)` | **+0.1816** | **Anatomical forward bend** ✅ |
| `rightLowerArm.z +90°` | `(0,0,0)` | `(+0.289, +0.154, 0.000)` | `-0.0475` | Flat XY swing (0 forward) |
| `rightLowerArm.y +90°` | `(0,0,0)` | `(+0.097, +0.208, +0.229)` | **+0.1816** | **Anatomical forward bend** ✅ |

---

## 7. Expression Time-Series Log for `cheer` (Fresh Instance → Post-Idle +2s)

| `t (s)` | `elapsed` | `pose_active` | `pose_w` | `aa` | `blink` | `happy` | `surprised` | `mouth_sum` | `eff_eye_close` | `eff_mouth_open` | `override_flag` |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.10 | 0.08 | true | 0.283 | 0 | 0 | 0.000 | 0.000 | 0 | 0.000 | 0.000 | 0 |
| 0.35 | 0.35 | true | 0.753 | 0 | 0 | 0.287 | 0.057 | 0 | 0.180 | 0.564 | 0 |
| 0.63 | 0.60 | true | 0.909 | 0 | 0 | **1.000** | 0.505 | 0 | **0.626** | **2.437** | 0 |
| 0.88 | 0.88 | true | 0.971 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 1.42 | 1.40 | true | 0.996 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 1.98 | 1.95 | true | 1.000 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 2.47 | 2.40 | true | 1.000 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 2.75 | 2.40 | true | 0.322 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 3.33 | 2.40 | true | 0.033 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 3.88 | 2.40 | true | 0.004 | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 4.14 | 0.00 | **false** | **0.000** | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |
| 4.67 | 0.00 | **false** | **0.000** | 0 | 0 | **1.000** | **1.000** | 0 | **0.626** | **3.205** | 0 |

**Exact latch point:** between `t=0.35s` and `t=0.88s` (`happy` hits `1.0` at `t=0.63s`, `surprised` hits `1.0` at `t=0.88s`). When `pose_active` turns `false` at `t=4.14s`, **no reset fires** and both remain stuck at `1.0` indefinitely.

### Sequential Leak Reproduction (Exact `REPORT.md` Order)

| Order | Clip | `pre` exprs | `post` exprs | `post` eye close | `post` mouth open |
|---:|---|---|---|---:|---:|
| 1 | `talking_1` | `{}` | `{happy: 0.944}` | 0.591 | 1.561 |
| 2 | `wave` | `{happy: 0.944}` | `{happy: 1.000}` | 0.626 | 1.654 |
| 3 | `shrug` | `{happy: 1.000}` | `{happy: 1.000, relaxed: 1.000, surprised: 0.800}` | 0.734 | 2.936 |
| 4 | `think` | `{happy: 1.0, relaxed: 1.0, surprised: 0.8}` | `{happy: 1.0, relaxed: 1.0, surprised: 0.8}` | 0.734 | 2.936 |
| 5 | `cheer` | `{happy: 1.0, relaxed: 1.0, surprised: 0.8}` | `{happy: 1.0, relaxed: 1.0, surprised: 1.0}` | 0.734 | **3.246** |
| 6 | `hug` | `{happy: 1.0, relaxed: 1.0, surprised: 1.0}` | `{happy: 1.0, relaxed: 1.0, surprised: 1.0}` | 0.734 | **3.246** |

---

## 8. Per-Clip Scorecard (Current Broken State, Fresh Instances)

| Clip | Max `aa` | Max `eff_mouth_open` | Max `eff_eye_close` | `upperArm` Δ present? | `lowerArm` Δ | Hands Front/Behind (`handZ-chestZ`) | Arms Reset OK? | Face Reset OK? | Overall |
|---|---:|---:|---:|---|---:|---|---|---|---|
| `talking_1` | 0.00 | 1.65 | 0.63 | ✅ R `(40,8,14)` | R `73°` | ❌ Behind (`-0.288 m`) | ✅ `0.00°` | ❌ `happy=1.0` | ❌ |
| `wave` | 0.00 | 1.65 | 0.63 | ✅ R `(17,0,-96)` | R `32°` | ⚠️ Back (`-0.104 m`) | ✅ `0.00°` | ❌ `happy=1.0` | ❌ |
| `shrug` | 0.00 | 1.59 | 0.11 | ✅ L/R `(26,0,±16)` | L/R `81°` | ❌ Behind (`-0.213 m`) | ✅ `0.00°` | ❌ `rlx=1.0, sur=1.0` | ❌ |
| `think` | 0.00 | 0.04 | 0.11 | ✅ R `(60,-8,-55)` | R `130°` | ❌ Behind (`-0.233 m`) | ✅ `0.00°` | ❌ `rlx=1.0` | ❌ |
| `cheer` | 0.00 | **3.20** | **0.63** | ✅ L/R `(16,0,±109)` | L/R `28°` | ✅ Front (`+0.078 m`)* | ✅ `0.00°` | ❌ `hpy=1.0, sur=1.0` | ❌ |
| `hug` | 0.00 | **1.69** | **0.73** | ✅ L/R `(59,28,±14)` | L/R `115°` | ❌ Behind (`-0.259 m`) | ✅ `0.00°` | ❌ `hpy=1.0, rlx=1.0` | ❌ |

*\*`cheer` hands are slightly forward only because raising the arm past 90° (`109°`) flips the backward X-tilt into `+Z`!*

---

## 9. Explicit Answers to Diagnostic Questions

1. **Which exact line(s) latch the expression, and which end paths miss reset?**
   - Latch/ratchet: `web/vrm/avatar.js:2419-2420` (`applyPoseOverrides` adds `weight * poseWeight` onto `manager.getValue(name)` every frame).
   - Missing clear: `web/vrm/avatar.js:1997-2001` (`applyLookAtAndExpressions` only clears `activeIntentExpressions`), `avatar.js:2478` (`applyAnimatedFrame` passes `clearMissing = false`), `avatar.js:2305-2326` (`stopPose`), `avatar.js:2382-2388` (`updatePoseLayer` end), and `avatar.js:1555-1561` (`clearModelState`).
   - Also latent: `src/avatar/vrm_renderer.py:2172` (`_apply_fx_action`) fires `set_expression(name, 1.0)` with no timer/reset.
2. **On MIMI2 VRM, what blendshapes exist and what does `happy` do to eyes?**
   - 14 expressions (see table §2). `happy` = `Fcl_ALL_Joy`, which closes eyes **`0.6261`** and opens mouth **`1.6536`** relative to `aa=1.0`. `surprised` = `Fcl_ALL_Surprised` opens mouth **`1.5510`**.
3. **Why does Studio look correct while Step 16f is wrong?**
   - For **bones**: Studio and Runtime are **identical** (`0.00°` / `0.0000 m` diff). Both share the inverted `arm.forward` sign in `config/body_spec.json`.
   - For **face**: Studio clears all `state.expressionNames` every frame (`web/studio/studio.js:571-573`), whereas Runtime leaks/ratchets pose expressions.
4. **Is `upperArm` keyframed in `wave`? Does runtime resolve it? What overwrites it?**
   - Yes (`rightArm.raise: 58° → 96°`), yes (resolved & applied to `-96°`), nothing overwrites it. The backward `forward` tilt + Z-axis forearm droop + wide sleeve cause the awkward silhouette.
5. **What is the elbow/shoulder flexion sign convention mismatch, and where is the single boundary to fix it?**
   - Single boundary: **`config/body_spec.json`**:
     - `leftArm.forward` (`:102`) & `rightArm.forward` (`:111`): flip `sign` from `1.0` to **`-1.0`** (so `+forward` moves toward `+Z` / viewer).
     - `leftForearm.bend` (`:119`) & `rightForearm.bend` (`:126`): change from `axis: "z"` (`-1/+1`) to **`axis: "y"`** (`-1/+1`) for anatomical forward elbow flexion (and re-author `wave`/`think`/`shrug`/`hug` if needed after testing with rest-to-bent calibration).
6. **Is the `0.0s rest` contamination a capture-order artifact or a real runtime latch?**
   - **Both.** Proved by running the exact `REPORT.md` clip order on one page (reproduces the exact contamination) AND by running every clip on a fresh page (clean `0.0s`, permanently latched at `post-idle +1s`).

---

## 10. Proposed Minimal Fix Plan (In Order)

1. **Expression ownership + reset + face-safe capping (`web/vrm/avatar.js`, `src/avatar/vrm_renderer.py`)**
   - Track `poseManagedExpressions` (and `fxManagedExpressions`) in `avatar.js`, reset all previously written expression keys to `0` at the top of **both** `applyPoseFrame()` and `applyAnimatedFrame()`, and clear them in `stopPose()` and `clearModelState()`.
   - Make `applyPoseOverrides()` compose from the clean base frame (instead of ratcheting previous frame's `getValue()`), and clamp mouth viseme sum (`aa+ih+ou+ee+oh <= mouth_max` / `1.0`).
   - Add duration/clear timer to `VrmRenderer._apply_fx_action()` so `fx` actions respect `config/body_actions.json` durations.
   - Apply `face_safe` scaling (or lower authored gesture weights in `assets/poses/gestures/*.json`) so `cheer` stays open-eyed with mouth ≤ `0.35`.
2. **Fix single pose-sign boundary (`config/body_spec.json`)**
   - Flip `leftArm.forward` / `rightArm.forward` `sign` to `-1.0` (character faces `+Z`).
   - Switch `leftForearm.bend` / `rightForearm.bend` to `axis: "y"` (`-1/+1`) and update `body_spec.json` comment.
   - Re-verify `calib_a..d`, `wave`, `think`, `hug`, `shrug`, `talking_1`, `cheer` and `tests/test_pose_parity.py` + `tests/test_vrm_arm_numeric.py`.
   - Fix `mirrorKey` sign handling for `twist` controls in `web/studio/studio.js` if needed.
3. **Regression test & regenerated annotated sheets**
   - Add a Chromium assertion in `tests/test_vrm_arm_numeric.py` that after every clip ends + idle, `|aa| < 0.05`, `blink < 0.05`, `happy/surprised/relaxed < 0.05`, `mouth_sum < 0.05`, and arm deltas `< 1°`.
   - Re-render all 6 annotated 7-frame strips + calibration grids + update `diagnosis.md` with before/after frames.

Raw measurements are saved in [`metrics.json`](metrics.json).

---

## 11. Final Resolution (Steps 1–3 Complete)

### Fixes Applied

1. **Step 1 — Expression ownership, reset, and effective caps** (`web/vrm/expression_conflicts.js`, `web/vrm/avatar.js`, `src/avatar/vrm_renderer.py`, `assets/poses/gestures/*.json`):
   - Layered expression composition from base/mood, procedural (blink/lip-sync), `directExpressions`, and `poseManagedExpressions` — eliminating frame-by-frame ratcheting.
   - Tracked and cleared pose/fx-owned expressions on stop, pause/interrupt, clip switch, fade-out end, `clearModelState()`, and `swap_model()`.
   - Honored `duration` in `VrmRenderer._apply_fx_action()`, zeroed mouth state on true audio end (`clear_mouth_envelope(has_audio=False)`), and clamped viseme sum `<= 1.0`.
   - Added model-agnostic effective-output caps (`DEFAULT_FACE_CAPS`: `eyeCloseMax: 0.15`, `mouthOpenMax: 0.35`, `speakingMouthBudget: 0.08`, `visemeSumMax: 1.0`) derived from the loaded VRM's morph projections.
   - **Unknown-model fallback:** For any VRM without measured morph conflict data, conflict projection falls back to `{eye: 0, mouth: 0}` (no silent crash, caps remain enforced via `DEFAULT_FACE_CAPS`).
   - Re-authored facial presets in `cheer`, `hug`, `shrug`, `think`, `wave`, `talking_1`, `talking_2`, `talking_3`, `count`, `explain`, and `heart`.

2. **Step 2 — `+Z` forward axis, local-`Y` forearm bend, and twist symmetry** (`config/body_spec.json`, `READMES/step16i/measurements.md`, `assets/poses/gestures/cheer.json`, `assets/poses/gestures/think.json`):
   - Updated documented forward axis to **`+Z`** (`leftEye.z - head.z = +0.0232 m`).
   - Flipped `chest.lean`, `spine.lean`, `hips.lean` to `x(+1)`; flipped `*Shoulder.forward` and `*Arm.forward` to `x(-1)`.
   - Switched `leftForearm.bend` → `y(-1)` and `rightForearm.bend` → `y(+1)` (`dZ = +0.229 m`).
   - Functional twist test proved both `arm.twist` and `wrist.twist` were antisymmetric; fixed `leftArm.twist` and `leftWrist.twist` to `y(-1)` (mirror-symmetric to `0.0000 m`).
   - Tuned `cheer.json` and `think.json` body poses; verified `0` collisions and `0.0000 m` Studio↔Runtime parity across all 4 calibration poses (`step2/calib_a..d_step2.png`).

3. **Step 3 — Pose/gesture audit, regression tests & final evidence** (`tests/test_vrm_arm_numeric.py`, `tests/test_body_spec.py`, `READMES/diagnosis/step3/pose_audit.json`):
   - Audited all 12 starter poses (`assets/poses/*.json`) and all 12 manifest gestures (`assets/poses/gestures/*.json`); all return clean `post_idle_exprs: {}`.
   - `config/body_actions.json` and `config/touch_reactions.json` confirmed unaffected (no `lean`/`forward`/`forearm.bend` keys).
   - Added `test_step3_facing_axes_caps_and_leaks` in `tests/test_vrm_arm_numeric.py` and updated sign/axis assertions in `tests/test_body_spec.py`.

### Final Step 16f Scorecard (`step2/step2_metrics.json`)

| Clip | Max `eff_mouth_open` | Max `eff_eye_close` | Max `happy` / `relaxed` | `handZ-chestZ` L range | `handZ-chestZ` R range | Collisions | Post-idle expr / arm err | Status |
|---|---|---|---|---|---|---|---|---|
| `talking_1` | `0.245` | `0.093` | `0.148 / 0` | `[-0.057, -0.048]` | `[-0.048, +0.335]` | `0` | `{}` / `0°` | ✅ |
| `wave` | `0.248` | `0.094` | `0.150 / 0` | `[-0.048, -0.048]` | `[-0.048, +0.077]` | `0` | `{}` / `0°` | ✅ |
| `shrug` | `0.008` | `0.022` | `0 / 0.200` | `[-0.048, +0.257]` | `[-0.048, +0.257]` | `0` | `{}` / `0°` | ✅ |
| `think` | `0.000` | `0.000` | `0 / 0` | `[-0.048, -0.028]` | `[-0.048, +0.197]` | `0` | `{}` / `0°` | ✅ |
| `cheer` | `0.297` | `0.112` | `0.179 / 0` | `[-0.048, -0.026]` | `[-0.048, -0.026]` | `0` | `{}` / `0°` | ✅ |
| `hug` | `0.141` | `0.073` | `0.080 / 0.213` | `[-0.048, +0.319]` | `[-0.048, +0.293]` | `0` | `{}` / `0°` | ✅ |

### Starter Poses & Remaining Gestures Audit (`step3/pose_audit.json`)

| File | Classification | `L handZ-chestZ` | `R handZ-chestZ` | `headZ-hipsZ` | Max eye / mouth | Cols | Post-idle | Status |
|---|---|---|---|---|---|---|---|---|
| `poses/bow.json` | sign/axis only | `+0.129` | `+0.129` | **`+0.227`** (leans forward!) | `0.033 / 0.012` | `0` | `{}` | ✅ |
| `poses/count_three.json` | sign/axis only | `[-0.076, -0.048]` | `[+0.073, +0.261]` | `-0.029` | `0.133 / 0.350` | `0` | `{}` | ✅ |
| `poses/excited.json` | sign/axis only | `-0.122` (arms up/wide) | `-0.122` | `-0.078` | `0.074 / 0.350` | `0` | `{}` | ✅ |
| `poses/explain.json` | sign/axis only | `+0.154` | `+0.290` | `-0.028` | `0.133 / 0.350` | `0` | `{}` | ✅ |
| `poses/heart_hands.json` | sign/axis only | `+0.215` | `+0.215` | `-0.014` | `0.137 / 0.350` | `0` | `{}` | ✅ |
| `poses/idle_sway.json` | sign/axis only | `[-0.008, 0.000]` | `[-0.008, 0.000]` | `-0.029` | `0.027 / 0.010` | `0` | `{}` | ✅ |
| `poses/listen.json` | sign/axis only | `+0.098` | `+0.035` | `-0.029` | `0.038 / 0.015` | `0` | `{}` | ✅ |
| `poses/shrug.json` | sign/axis only | `+0.257` | `+0.257` | `-0.044` | `0.033 / 0.245` | `0` | `{}` | ✅ |
| `poses/shy.json` | sign/axis only | `+0.271` | `+0.312` | `+0.045` | `0.149 / 0.350` | `0` | `{}` | ✅ |
| `poses/tease.json` | sign/axis only | `+0.020` | `+0.293` | `-0.028` | `0.139 / 0.350` | `0` | `{}` | ✅ |
| `poses/think.json` | sign/axis only | `-0.028` | `+0.060` | `-0.033` | `0.027 / 0.010` | `0` | `{}` | ✅ |
| `poses/wave.json` | sign/axis only | `-0.048` | `[+0.022, +0.078]` | `-0.029` | `0.133 / 0.350` | `0` | `{}` | ✅ |
| `gestures/count.json` | facial re-authored | `[-0.076, -0.057]` | `[+0.084, +0.261]` | `-0.029` | `0.133 / 0.350` | — | `{}` | ✅ |
| `gestures/explain.json` | facial re-authored | `[+0.154, +0.178]` | `[+0.290, +0.307]` | `-0.028` | `0.133 / 0.350` | — | `{}` | ✅ |
| `gestures/heart.json` | facial re-authored | `[+0.201, +0.215]` | `[+0.201, +0.215]` | `-0.014` | `0.129 / 0.304` | — | `{}` | ✅ |
| `gestures/point.json` | sign/axis only | `[-0.048, -0.028]` | `[+0.135, +0.176]` | `-0.029` | `0.125 / 0.331` | — | `{}` | ✅ |
| `gestures/talking_2.json` | facial re-authored | `[+0.255, +0.334]` | `-0.057` | `-0.029` | `0.094 / 0.248` | — | `{}` | ✅ |
| `gestures/talking_3.json` | facial re-authored | `-0.052` | `[+0.264, +0.332]` | `-0.029` | `0.094 / 0.248` | — | `{}` | ✅ |

Visual contact sheet of all 12 starter poses + rest reference: [`step3/starter_poses_step3.png`](step3/starter_poses_step3.png) (`0` collisions on all 12, raw counts in [`step3/starter_pose_collisions.json`](step3/starter_pose_collisions.json)).

Note: `bow.json` leans strongly **forward** (`headZ - hipsZ = +0.227 m`, both hands `+0.129 m` in front of chest) with zero value edits needed after the Option A spec fix. All starter poses & gestures respect `eff_eye_close <= 0.15` and `eff_mouth_open <= 0.35` (at cap) and reset to `{}`.

