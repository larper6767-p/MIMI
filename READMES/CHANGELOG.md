# Changelog and historical build notes

> This file preserves the original feature-by-feature development log. It is
> historical, not the current setup guide. For current installation, features,
> and commands, see [README.md](README.md). For the module map, see
> [ARCHITECTURE.md](ARCHITECTURE.md). Feature 12 (real pre-recorded SFX clips)
> was removed in Step 23; its entries below are retained as history.

## 2026-12-29 - Step 23: remove legacy SFX clip system

The pre-recorded sound-effect clip system (Feature 12) is removed. Fish Audio
voice-direction cues (`{{fish:<cue>}}`) already cover non-verbal sounds inside
the voice itself, so the old clip/splice layer was dead weight.

- **Deleted:** `src/core/sfx.py`, `src/core/sound_splice.py`,
  `config/sfx.yaml`, the 34 files in `assets/sfx/` (33 WAVs plus its README),
  `tools/gen_sfx.py`, `tools/gen_sfx_foley.py`, and the four SFX-only test
  modules (`test_sfx.py`, `test_sfx_gen.py`, `test_sfx_foley.py`,
  `test_sound_splice.py`). Total: 43 files, 3,188,690 bytes / about 3.19 MB
  (1,614 text lines).
- **Audio pipeline:** removed the SFX imports, `SfxPlayer`, `detect_sfx`,
  `split_text`, `_clean_parts`, `_sfx`, `_cue_busy`, `_cue_beat`, the
  splice/cue part path, `sfx_hits` in the audio queue, and the SFX stop call.
  Sentence queue items are plain `(gen, reveal, speech, mood, tags, t0)` again
  and audio items are `(gen, reveal, mood, tags, data, t0)`. Normal TTS
  synthesis/playback and Fish `{{fish:...}}` cue conversion are unchanged.
  `clean_for_speech` keeps its sound-script symbol stripping.
- **Settings/panel:** no SFX setting existed in `config/settings_schema.json`
  or the control panel. A stale `"sfx"` key in a saved `personality.json` is
  ignored silently (regression test added).
- **Kept:** `pygame-ce` remains for TTS playback, lip-sync envelope decoding,
  and doctor checks. Feature 7 (`src/emotion/sound_script.py`,
  `config/sound_scripts.json`, and the sound-script prompt section) is
  unchanged in this step; the A/B/C decision is documented in
  [step23/AUDIT.md](step23/AUDIT.md).
- **Tests:** 43 SFX-only tests deleted (42 in the four dedicated SFX modules
  plus `test_marker_text_triggers_sfx_payload` in `test_body_stats.py`); shared
  audio tests updated for the simplified queues; added schema and legacy-config
  regression tests. Full suite: 1,515 passed / 6 skipped before; 1,474 passed /
  6 skipped after. See the verification report in
  [step23/AUDIT.md](step23/AUDIT.md).

## 2026-12-24 - Step 20: remove Live2D completely

Live2D is removed from the repository. VRM is the only 3D renderer and sprites
are the sole, independent fallback.

- **Removed implementation and assets** - deleted `src/live2d_face.py`,
  `src/motion3_player.py`, `src/avatar/live2d_map.py`, `src/core/drag_physics.py`,
  `src/emotion/controller.py`, Live2D configs/maps/moods/emotion/drag-physics
  files, Live2D tools and diagnostics, Live2D tests/goldens/fixtures, and the
  complete `characters/marin/live2d/` asset folder. `requirements.txt`,
  `requirements.lock`, `requirements-ci.txt`, `pytest.ini`, and `diagnose.bat`
  no longer include `live2d-py`, PyOpenGL, or Live2D diagnostics. In total 45
  tracked files and 46,944 deleted lines were removed (including binary assets).
- **VRM primary, sprite sole fallback** - `src/avatar/factory.py` selects VRM
  only and returns `None` for sprites when the model is missing, the runtime is
  unavailable, or initialisation fails. The missing-model check happens before
  importing the VRM web widget. `config/avatar.json` accepts only `vrm` or
  `sprite`; `sprites`, unknown values, and legacy `live2d` values map to sprite,
  the stale `live2d` section is dropped, and a legacy flat `live2d.json` is
  ignored. The template defaults to `vrm`; release builds without `--with-model`
  generate a clean `renderer: "sprite"` config and exclude `characters/`.
- **Simplified semantic layer** - `Capabilities` drops `raw_params`, `fx`, and
  `supports_motion_files`; `AvatarRenderer` drops
  `set_drag_physics_enabled`; `avatar.intents` drops the raw escape hatch.
  `config/body_actions.json` now uses semantic `intents` and
  `expression_any` requirements, and the behavior director emits only
  `DIRECTOR_INTENTS` (touch eye gestures use semantic `eye.*.open`).
- **No-caps default** - `caps=None` now means no renderer capabilities are
  known (sprite fallback/pre-load): `action_available()` is false for every
  action, `build_body_prompt()` returns an empty string, and `extract_tags()`
  drops non-mood action tags while mood tags stay independent. The legacy
  "assume Live2D" prompt branch is gone. Runtime app gating uses the actual
  renderer state (`_has_renderer` / capabilities), so a missing model does not
  inject body or state prompts.
- **Tests and docs** - updated renderer/config/factory/body/state/director/touch/
  VRM/release tests, added `tests/test_app_startup_fallback.py` to prove clean
  sprite fallback and no reachable Live2D code in a fresh process, and rewrote
  ADR 0001 plus README, ARCHITECTURE, BEHAVIOR_DIRECTOR, characters README, and
  setup/contributing notes.

## 2026-12 - VRM Phase 2, Step 19: model-agnostic poses and gestures

VRM rest/pose handling now derives from each loaded model instead of assuming
MIMI2's humanoid bone map.

- `web/vrm/avatar.js` captures the normalized humanoid rotation baseline of
  each model at load (`modelRestPose`), composes it additively with the
  configured `rest_pose` offsets into `effectiveRestPose`, and applies every
  pose layer, hand pose, intent, gesture timeline and clip relative to that
  model's own effective rest.  Rest baselines and notices are never carried
  across a swap.
- Missing bones are skipped individually and visibly: JS emits `pose_notice`
  events plus console warnings; Python `body_spec.py`, `vrm_hands.py`,
  `pose_engine.js` and `vrm_renderer.py` record/surface the same notices.  A
  missing `upperChest`, shoulder or finger never aborts a pose or leaves other
  bones mid-pose.  Renderer warnings use `RateLimitedWarner`.
- Model swaps clear all old-model state in both Python and JS (rest baseline
  and offsets, active pose/clip/gesture, hand pose, intents, expression
  overrides, notices and caches) before the new model captures its rest
  baseline.
- Added deterministic CC0-1.0 synthetic fixtures `synthetic_vrm0_sparse.vrm`
  (VRM 0.0, 17 bones) and `synthetic_vrm1_reduced.vrm` (VRM 1.0, 50 bones),
  generated by `tools/make_synthetic_vrm_fixtures.py`.  The Step 16f numeric
  suite now runs on MIMI2, both synthetic fixtures and an optional local MIMI
  variant; new browser/pure tests cover missing-bone skips, protocol notices
  and mid-gesture swaps.  Full results and limitations are in
  `READMES/step19/REPORT.md`.

## 2026-12 - Voice direction (non-verbal sound cues)

- **Prompt layer** — `config/voice_direction.json` holds the voice description,
  preferred/avoided cues, expressiveness target, default mood, and per-sentence
  cap. `emotion.voice_direction.build_prompt_block()` injects the sentinel-only
  voice-direction rules (paragraphs on placement, frequency, emotion matching,
  and conflict resolution) into the system prompt once per turn; the current
  mood fills the `{current_mood}` slot.
- **Post-processing** — the model emits cues only as `{{fish:<cue>}}` sentinels.
  Known cues become Fish Audio `[<cue>]` tags in the TTS text only; sentinels
  and tags are stripped from the bubble, CLI display, history, and memory.
  Unknown/malformed sentinels are dropped, at most three cues are kept per
  sentence, and split streamed sentinels are held back by the display filter.
  `enabled: false` restores the previous prompt/TTS behaviour.
- Tests cover config validation, prompt substitution, conversion/stripping,
  the per-sentence cap, streamed display filtering, Speaker wiring, and the
  real system-prompt section.

## 2026-12 - Step A1: provider upgrades

Gemini joins the brain, Fish TTS moves to `s3-pro-free`, and live/smoke
benchmarks cover providers and STT.

- **Gemini brain (`core/model.py`)** — `personality.json` accepts
  `llm_provider: "gemini" | "ollama"`. `GEMINI_MODEL` overrides the `gemini-3.5-flash` default;
  `gemini_thinking_level` defaults to `"low"` (`minimal/low/medium/high`) and is
  sent as `thinking_config.thinking_level` with no `thinking_budget`.
- Streaming uses `client.models.generate_content_stream`. System messages move
  to `system_instruction`, assistant turns become `model`, adjacent same-role
  turns merge, and a trailing assistant turn gets a user `"Continue."` turn.
  Temperature/top_p/top_k are omitted for Gemini 3.x (the ignored temperature
  arg is logged once), up to five stop sequences are sent, usage includes
  thought tokens, and finish reasons map to `stop`/`length`/`content_filter`.
  Gemini vision uses inline PNG parts. `google-genai` retry options cover
  transient 429/5xx responses.
- **Turn fallback** — after Gemini auth/payment/permission/rate-limit/server/
  timeout/connection failures, safety-blocked replies, or empty responses, the
  turn falls back `gemini -> ollama`. A provider is never switched mid-reply.
  Missing `GEMINI_API_KEY` when `llm_provider` is `gemini` logs a clear error and
  falls back to Ollama at config load.
- **Fish TTS** — default and shipped `tts_model` changed to `s3-pro-free`;
  `latency` is not sent and `speed` remains supported by `fish-audio-sdk` 1.3.0.
  The LRU cache key already includes the model, so old `s2.1-pro-free` clips
  can never be reused after the switch.
- **Tools** — `tools/provider_smoke.py` performs one live streamed Gemini reply
  and one Fish `s3-pro-free` synthesis using `.env`, reporting time-to-first-
  token, time-to-first-audio-byte, and redacted errors. `tools/stt_bench.py`
  benchmarks `large-v3-turbo`, `distil-large-v3.5`, and `small.en` across beam
  sizes `1/2/5/10`, printing model load time, per-clip latency, and WER when
  references are supplied. `distil-large-v3.5` loads through
  `core/whisper_cache.py`; faster-whisper production defaults are unchanged.
- Dependencies add `google-genai` to `requirements.txt`, `requirements-ci.txt`,
  and `requirements.lock`; `.env.example` documents `GEMINI_API_KEY` and
  `GEMINI_MODEL`. Fake-client tests cover conversion, stop caps, ignored
  temperature, usage/finish mapping, vision, summarisation, and 429/empty/
  blocked fallback.

## 2026-12 - Step 18a: one control panel for everything

A single generated window, opened from the tray or the right-click menu, now
covers every user-facing setting without touching the pet's rendering path.

- `config/settings_schema.json` is the source of truth: 60 settings across nine
  tabs (Home, Avatar, Face, Voice, Behaviour, Brain, Calibration, System,
  Studio), with labels, ranges, defaults, storage, apply mode, and one-line
  descriptions. Buttons are actions, not stored values.
- `src/core/settings.py` validates the schema, resolves each storage kind
  (`avatar`, `personality`, `state`, `json`, `env`, `none`, `action`), coerces
  values, masks secrets, and writes atomically through `core/atomic.py`.
  Unknown keys survive; secrets go only to `.env`, never to tracked config or
  the page.
- `src/gui/panel_bridge.py` is the Qt-free apply/reset/undo/action/state layer.
  Live changes call the same setters the app uses; restart-only changes are
  marked "needs restart"; per-setting reset, per-tab reset, and a single undo
  step are supported.
- `src/gui/panel_server.py` serves `web/panel/` from `127.0.0.1` on an
  ephemeral port with a per-session token and same-origin checks. No remote
  URLs, CDNs, or CORS. `src/gui/panel_window.py` is a normal, non-always-on-top
  `QWebEngineView` window (minimum 900x650); closing it stops the server and
  leaves no timers behind.
- `web/panel/` is the pastel light/dark UI: sidebar navigation, rounded cards,
  large controls with live values, inline SVG icons, a vendored Nunito font,
  keyboard focus states, mood preview chips, a doctor table, and a Studio
  placeholder. The tray and right-click menus both open it; it can also be
  opened in the browser.
- New VRM live setters cover mouth cap/gain/floor, lip-sync enable/offset,
  blink, cursor gaze strength/follow, idle clips, talking gestures, expression
  preview, and per-model expression-tag mapping. `Speaker` can change voice id
  and TTS model live; recording honours `EVELYN_MIC_DEVICE`; proactive limits
  can change without a restart.
- Tests: schema coverage, bridge apply/reset/undo/secrets, server token/origin/
  static safety, a Playwright smoke pass over every tab, slider, theme, secret,
  and per-tab reset, plus the existing full suite. Screenshots for every tab in
  light and dark live in `READMES/step18a/`. A real VRM renderer benchmark held
  30 fps median with the panel closed and open. Live2D goldens are untouched.
- This step deliberately stops before any animation/Studio work; Studio is a
  placeholder only.

## 2026-12 - VRM Phase 2, Step 16i: face-safe moods

Mood expressions no longer close her eyes or pin her mouth open while she
speaks.

- Measured MIMI2 (and MIMI3/MIMI4, identical): the presets are combined morphs
  (`happy` -> `Fcl_ALL_Joy`, `surprised` -> `Fcl_ALL_Surprised`), and every
  override flag is already `none`.  The reported hypothesis about
  `overrideBlink`/`overrideMouth = block` does not hold on this model; the
  conflict is inside the combined morph.  At the old weights, `excited` left
  the eyes 37 % open and the mouth at 2.44x rest, and `joyful`/`love` were
  similar - with blink fully closed the eyes still reached 0, so blink itself
  was never blocked.
- The page now measures each expression's eye/mouth conflict from the real
  morph deltas and clears blink/mouth overrides on non-blink expressions.
  `happy` measures 0.63 blink-equivalents of eye closure and 1.65
  `aa`-equivalents of mouth opening per unit weight.
- Mood expression weights are capped by an eye-open floor (0.8) and a mouth
  budget (0.08 speaking, 0.35 idle), with per-mood `speaking_max_weight` caps.
  For example `joyful`'s happy weight drops from 0.8 to 0.048, giving 0.97 eye
  openness and 0.08 mood mouth over the lip sync.  Blink and lip sync keep
  their full range.  The remaining trade-off is that the combined morph cannot
  be split into a smile-only part, so the mood's facial contribution is subtle
  while the head/body intents still carry it.
- `avatar/vrm_moods.py` owns `face_safe_weights()`; the VRM renderer re-derives
  it every tick and logs when a mood is capped.  Live2D and its goldens are
  untouched.

## 2026-12 - VRM Phase 2, Step 16h: click-through around her

In VRM mode the empty space around Evelyn now belongs to the desktop: clicks
there reach whatever is behind her, while her body, bubble, input box, status
pill, and resize strips stay interactive.

- The page renders her into a small offscreen target (<= 192 px on the long
  side) at most ten times a second, packs the alpha coverage into a 1-bit
  bitmask, and sends it as the new `silhouette_mask` event (MSB-first,
  top-down, base64).  Identical frames are dropped by hash.  The GPU readback
  uses three's async PBO path when available, so it never stalls a frame.
- The Windows side polls the global cursor at ~30 Hz and toggles
  `WS_EX_TRANSPARENT` (never the window shape): 1.6 us per point test versus
  ~5 ms to rebuild a `QRegion` from the bitmap.  A 120 ms debounce before going
  transparent and an immediate switch back mean the first hover click is never
  lost; a press that began on her latches the window interactive until release.
- Cursor gaze already polls `QCursor.pos()`, so it keeps working while the
  window is pass-through.
- `vrm.click_through` (default true) and `vrm.click_through_margin_px`
  (default 6) live in `config/avatar.json`; the tray View menu has a
  "Click-through" toggle that writes the setting back.  Live2D and sprite modes
  are unchanged.

## 2026-12 - Step 16g: voice setup, doctor, dedupe and maintenance

- **Voice id is validated once at startup.** `config/personality.json` shipped
  `"voice_id": ""`, so every TTS call sent `reference_id=""` and Fish Audio
  answered HTTP 400 while the app only logged a warning.  `core/voice_id.py`
  now resolves `FISH_VOICE_ID` (new, documented in `.env.example`) →
  `personality.json voice_id` → preset default, strips whitespace, accepts a
  pasted `fish.audio` URL, and requires `^[A-Za-z0-9_-]{1,128}$`.  Missing or
  invalid ids log **one** ERROR with the fix, show one bubble hint, and stop
  per-sentence API calls.
- Checked against fish-audio-sdk 1.3.0: `reference_id` is optional
  (`str | None = None`), so `FISH_DEFAULT_VOICE_FALLBACK=1` can opt into the
  account's default voice; it is off by default.  The SDK's declared models are
  `speech-1.5`, `speech-1.6`, `s1`, `s2-pro`; `s2.1-pro-free` is not declared
  but is passed through unvalidated, so the doctor reports it as a warning
  rather than a failure.
- **Doctor:** `run.bat --doctor` / `python -m src.doctor` prints a colour-coded
  table: `.env` keys, voice id, model name, config, data dir, Whisper cache,
  VRM asset (with Git-LFS pointer detection), renderer availability,
  input/output devices, protocol version, Ollama reachability, plus opt-in
  `--tts` (saves a WAV, prints bytes + duration, `--play` to hear it) and
  `--llm`.  Exits non-zero when a required check is red.
- **Fact dedupe works again.** `semantic_dedupe` called the non-existent
  `vector_store.query()`, and the failure was swallowed at DEBUG.  It now uses
  `search_memories()` and its real dict results, warns once if the store
  fails, and compares **cosine** similarity.  chromadb has no `hnsw:space`
  configured, so it uses squared L2; both embedders are L2-normalised, giving
  `cos = 1 - d/2` (vs `1 - d` for cosine/IP).  The 0.92 threshold now means a
  cosine of 0.92 (L2 distance 0.16), not an arbitrary distance.
- `import keyboard` is behind `gui.startup.import_keyboard()`; a missing or
  unsupported package no longer stops the app from importing, and hotkeys are
  skipped with one log line.
- **Renderer policy ADR:** `docs/adr/0001-renderer-support.md` — VRM is
  primary, Live2D is supported but frozen (bug fixes only), sprite is the
  fallback.
- Moved `diagnose_live2d.py`, `diagnose_motion.py` and `test_live2d_minimal.py`
  to `tools/debug/`, updating `diagnose.bat`, the README table, release
  staging and each script's project-root calculation.  Live2D/VRM goldens are
  unchanged.

## 2026-12 - VRM Phase 2, Step 17: semantic body spec and Web Studio

A new body-relative vocabulary replaces hand-tuned per-bone numbers, and a local
Studio lets poses and timelines be authored against the real rig.

- `config/body_spec.json` defines 31 semantic controls (head, neck, chest/spine,
  shoulders, arms, wrists, hips) with degree ranges, measured signs, bone
  weights, plain-English descriptions, 16c head limits, 16e arm limits and the
  16e hand-pose names.  `avatar/body_spec.py` validates poses/timelines, clamps
  them, expands hands, composes the rest pose, rate-limits steps and exports a
  compact prompt block.  `web/studio/pose_engine.js` is the numeric twin; a
  Node/Python golden test compares bone degrees on MIMI2.
- Pose JSON is `{version, joints, hands, expressions, gaze}` with `part.control`
  keys.  Timelines are `[{t, ease, pose}, ...]` with `linear`, `smooth`,
  `ease_in`, `ease_out` and `step`.  A shared speed limit (540 deg/s by default)
  prevents teleporting between keys, and a collision guard compares hand/arm
  bone positions with the head (50 mm) and torso (40 mm).
- The pose layer runs on top of rest pose, VRMA clips, intents and the 16e hand
  pose layer, fades in/out, interrupts cleanly, and is exposed through
  `play_pose_timeline` / `stop_pose` in the Qt-to-page protocol.
- `web/studio/` is a three.js/three-vrm Studio served by `tools/studio.py` or
  the tray's **Open Studio** action.  It loads validated dropped `.vrm` files,
  has orbit/pan/zoom, spec sliders, click-to-select bones, a clamped rotate
  gizmo with L/R mirroring, hand presets, expression sliders, gaze, a keyframe
  timeline, pose/timeline save and load, Body Spec export, PNG screenshot,
  background colour and undo/redo.  All dependencies are vendored.
- `assets/poses/` ships 12 starter documents: think, shy, excited, explain,
  listen, tease, shrug, heart hands, bow, idle sway, wave and count 1-2-3.
- Tests cover spec/player numbers, JSON validation, Python/JS parity, collision
  cases, server APIs, every starter document on MIMI2, console errors and an
  opt-in headed scrub benchmark (111 FPS at 1280x800 locally).  Live2D goldens
  and the pet code paths are untouched.

Step 17 originally branched from `step16e-vrm-arm-gestures` (`68047e1`).
Step 16f carries the Step 17 body-spec, pose player, and Studio commit onto
`main` so its replacement gestures can use that player; see Step 16f below.

## 2026-12 - VRM Phase 2, Step 16f: pose-timeline gesture bugfix

The Step 16e arm and talking VRMA clips were authored against a T-pose base, so
playing them from the rest pose folded or lifted the arms wrongly.  The broken
arm/hand/talking clips are now rest-relative body-spec pose timelines played
through the Step 17 pose player.

- `assets/poses/gestures/manifest.json` lists 12 validated timelines: nine
  gestures (`wave`, `explain`, `shrug`, `point`, `think`, `cheer`, `hug`,
  `count`, `heart`) and three talking gestures (`talking_1`, `talking_2`,
  `talking_3`).  `avatar/vrm_gestures.py` is the trust boundary: it resolves
  files inside the gesture directory, validates each timeline through the
  Step 17 body spec, and records the manifest's `raised_arms` metadata.
- Starter poses are reused where they match (`wave`, `shrug`,
  `count_three` for `count`, `heart_hands` for `heart`, `explain`); the
  remaining gestures and talking timelines are authored in the same semantic
  vocabulary.  Every timeline starts and ends at rest, with an explicit 0.2 s
  rest hold so the first rendered frame is still rest even at low frame rates.
  `raised_arms` documents the raised sides: `explain` both (right 40°, left
  14°), `shrug` both (16°), `count` right (30°), `heart` both (24°), plus the
  raised `wave`, `point`, `think`, and `cheer` arms.
- **Deletion rather than track stripping.**  The 13 old gesture/talking VRMA
  files were deleted outright with their manifest entries; `idle_a`, `idle_b`,
  `nod`, `shake`, and `tilt` remain VRMA.  The old arm clips were authored as
  T-pose-relative data, so stripping only shoulder/arm/hand tracks would leave
  empty or misleading files and stale names.  `tools/make_vrma_clips.py` now
  emits only the five retained clips.  Legacy clip names remain aliases in the
  gesture manifest and in `caps.gestures` (`wave_big`, `hands_open_explain`,
  `point_forward`, `think_chin`, `hug_self`, `counting_fingers`,
  `heart_hands`, `cheer`, `shrug`) so existing `body_actions.json`
  `motion_any` gates still resolve.
- Body tags (`wave`, `explain`, `shrug`, `point`, `think`, `cheer`, `hug`,
  `count`, `heart`) and touch shortcuts resolve to pose timelines through
  `VrmRenderer.play_body_gesture`; touching or a body tag interrupts a talking
  gesture, and caps gating is unchanged, so Live2D and the `caps=None` prompt
  stay untouched.  The talking scheduler plays `talking_1..3` through the same
  pose player every 3–8 s while speaking, is config-gated by
  `vrm.talking_gestures_enabled` / `_min_s` / `_max_s`, never repeats back to
  back, and waits for the timeline duration before scheduling the next one.
- **Numeric safety in real Chromium** (`tests/test_vrm_arm_numeric.py`, MIMI2
  plus the local red/white MIMI variant, all 12 timelines): sampled at t=0,
  first frame, mid, last frame, and fade-in/out, arm bones equal rest within
  0.00° at both ends, non-raised upper arms never move closer to T-pose than
  rest, every gesture visibly moves (minimum measured 60.6°, threshold 5°), and
  the worst hand clearance is
  0.172 m from the head (threshold 0.05 m) and 0.119 m from the torso
  (threshold 0.04 m) on `hug`.  Finger sign, pose-layer finger precedence, and
  the arm clamp are also checked.
- **Performance** with the `wave` pose timeline looping in headed Chromium
  (640×800, Intel D3D11): 48.0 fps average and 48.0 fps minimum across three
  windows, 0 long tasks, 0 bounds recomputes (`tests/test_vrm_gesture_perf.py`,
  opt-in via `EVELYN_STEP16F_HEADED=1`; headless SwiftShader runs ~8–10 fps).
  Six 6-frame screenshot strips are in `READMES/step16f/` for `talking_1`,
  `wave`, `shrug`, `think`, `cheer`, and `hug`; the full report, including the
  model-identity finding for the Step 17 Studio screenshots, is in
  `READMES/step16f/REPORT.md`.

## 2026-12 - VRM Phase 2, Step 16e: arm and hand gestures

Evelyn now uses real arms and hands, with finger poses and gestures tied to what
she says.

- Measured the finger-curl axis and sign on `MIMI2.vrm`: local `+Z` moves every
  fingertip toward the palm on both hands.  `config/vrm_hand_poses.json` holds
  `relaxed`, `open`, `fist`, `point`, `peace`, `thumbs_up`, `ok`, and `three`
  as curl data; `avatar/vrm_hands.py` expands them to anatomical bones,
  skips missing fingers, and eases between poses at 30 and 60 fps identically.
- New CC0-1.0 procedural clips with real 30-96° arm range: `wave_big`,
  `point_forward`, `shrug`, `hands_open_explain`, `think_chin`, `cheer`,
  `hug_self`, `counting_fingers`, `heart_hands`, and `talking_1..3`.  Each has
  source/author/licence in the manifest, finger keyframes where useful, and a
  numeric check that the hands clear the head (>= 50 mm) and chest (>= 40 mm).
- Finger poses are a separate additive layer that skips bones a playing clip
  animates, so clips and poses never fight.  A per-arm-joint clamp (UpperArm
  170°, LowerArm 160°, Hand 85°) runs every frame; the Step 16c head clamp is
  unchanged.
- Body tags `[wave]`, `[shrug]`, `[point]`, `[think]`, `[cheer]`, `[count:3]`,
  `[heart]`, `[hug]`, and `[explain]` play the clips only on a renderer that
  advertises them, so the Live2D and `caps=None` prompts stay byte-identical.
- While speaking, a small `talking` gesture plays every 3-8 s (config-gated by
  `vrm.talking_gestures_*`), never repeating the same clip twice in a row, and
  is suppressed by touch or a body-tag clip.
- Perf with a gesture playing: 48 FPS, 0 long tasks, 0 bounds recomputes.

## 2026-12 - VRM Phase 2, Step 16d: lip sync quality

The VRM mouth now follows the voice with a narrower, steadier shape instead of
flapping wide.

- Measured a real recorded WAV (the former `assets/sfx/giggle_1.wav`, removed
  in Step 23) and a syllable-modulated stand-in voice through `build_envelope`:
  the old path
  peaked at 0.76/0.90 (30/60 fps) with 2.0/2.9 jitter per second; the new VRM
  shaper peaks at 0.36/0.33 with 0.96/0.97 jitter.  For the longer speech-like
  signal: max 0.92/0.97 -> 0.43/0.39, jitter 3.2/4.8 -> 1.6/1.7.
- `avatar/vrm_lipsync.py` is VRM-only and pure: `vrm.mouth_max` (0.55),
  `vrm.mouth_gain` (1.0), `vrm.mouth_floor` (0) and dt-scaled attack/release.
  Silence is exactly 0; the documented worst single-tick change is 0.25.
- The viseme blend is deterministic from the gated loudness band and only uses
  `oh`/`ou`/`ih`/`ee` when the model has them; `aa + viseme <= mouth_max`.
- The mouth clock now starts at the real playback time from the audio thread,
  and `vrm.lip_sync_offset_ms` (0 by default, can be negative) tunes residual
  latency.  `EVELYN_LIP_LOG=1` logs the GUI queue lag per sentence.
- No more random flap when TTS failed or no audio exists; the capped flap is
  kept only for real audio without a decodable envelope.
- The shared Live2D lip-sync module and its golden tests are unchanged.
- Perf unchanged: 48 FPS, 0 long tasks, 0 bounds recomputes in the Chromium
  probe (the same probe measured 48 FPS before this change; this display idles
  at ~48 in the headed browser).

## 2026-12 - VRM Phase 2, Step 16c: view controls and head-yaw diagnosis

VRM view control now covers pan, cursor-anchored zoom, body presets, and a full
over-the-top orbit, and the head no longer spins during a clip fade.

- **Diagnosis (a):** measured the head/neck chain relative to the chest in a
  real Chromium page.  Idle 0°/0°; cursor far left/right ±12° yaw; top/bottom
  ±10° pitch; corner 12.2°/9.9° with 1.6° roll.  Camera yaw 90° and 180° do not
  change head-relative angles.  Clip peaks sampled at the render rate:
  idle_a 2.1°/1.0°, idle_b 0.0°/1.5°, wave 4.0°/0.0°, nod 0°/14.1°,
  shake 6.0°/0° (18° at full per-frame rate), tilt 0°/15.2° roll.  The worst
  composed case (shake + maximum intents) briefly reached **131° yaw / 79°
  roll** because the additive intent was multiplied into the mixer's fade
  "original state" and got squared; this is the reported head spin.
- Fixed the root cause: reset every rest/intent bone before the mixer, capture
  rest as the mixer's original state before `play()`, and cross-fade clip
  switches with weights summing to 1.  A documented final clamp, applied after
  clips and intents, caps the head at ±50° yaw / ±35° pitch relative to the
  chest.  Across 1820 sampled frames of repeated clips with maximum intents the
  clamp held at exactly 50°/35° and never exceeded it.
- Controls (VRM only; Live2D dispatch is unchanged): **Shift-drag** pans the
  model in screen space (world pan stored in framing units, clamped to 0.4 and
  saved with the view); **Ctrl-drag or Alt-drag** orbits.  Ctrl+click still
  pokes until the pointer moves more than 4 px, then cancels the touch and
  orbits.
- Wheel zoom now anchors on the point under the cursor using the nearest
  projected humanoid bone (no skinned-mesh raycast) and the exact
  fixed-point dolly `T' = P + (T - P) * factor`.  Pitch is limited to ±80°,
  keyboard zoom reaches 0.08× the framing distance, and the near plane scales
  with distance so the face does not clip.  `hit_test` still works zoomed in.
- Tray **View** adds **Full body / Upper body / Face / Hands** presets (320 ms
  smoothstep tween in the existing animation loop) and **Reset view** also
  clears pan.  The page emits `view_state` so Python persists zoom-to-cursor and
  preset results.  The tray startup help line documents the new gestures.
- Protocol adds `zoom_at` and `view_preset`, extends `set_view` with
  pan/ease, and adds the `view_state` event.  Unit tests cover pan/orbit/zoom
  math, clamps, input dispatch, and the Ctrl+click threshold; a slow Playwright
  test verifies the cursor point stays fixed within 1.5 px, the Face preset
  centres the head, the pitch and head clamps, pan reset, and a zoomed hit test.
- Perf with a looping idle clip and orbit/pan/zoom/preset commands at ~18/s
  (800×900 CSS, Intel D3D11): **48 FPS**, 0 long tasks, 0 bounds recomputes,
  apply ~0.08 ms, `vrm.update` ~0.5 ms, render ~0.9 ms per frame.  48 FPS is the
  idle baseline for this display; the previous 60 FPS runs used a different
  display mode.

## 2026-12 - VRM Phase 2, Step 16b: idle VRMA scheduler

VRM mode now cycles its authored idle clips while genuinely idle.

- `VrmRenderer` schedules a random clip tagged `idle` every 12-30 s by
  default.  `vrm.idle_clips_enabled`, `vrm.idle_clip_min_s`, and
  `vrm.idle_clip_max_s` in `avatar.json` configure it (example file updated).
- It only runs when a model is loaded, liveliness > 0, idle is enabled, and no
  speech, body action, touch gesture, or other clip is active.  The same clip
  is never chosen twice in a row, and playback uses the existing 0.25 s VRMA
  crossfades.
- Speech start, touch, body actions, and `set_idle_enabled(False)` interrupt
  an idle clip immediately and reschedule it.
- Tests with a fake clock cover firing after the interval, suppression during
  speech, touch interruption, no back-to-back repeat, config disable, and
  `set_idle_enabled(False)`.
- With idle clips cycling every second in the Qt harness, orbit/zoom/resize/
  hover stayed at 60 FPS with 0 long tasks and 0 bounds recomputes during the
  scenarios.

## 2026-12 - VRM Phase 2, Step 16: VRMA animation clips

VRM mode can now play VRMA clips on the normalized humanoid, blended under
the director's procedural intent layer.

- Vendored `@pixiv/three-vrm-animation` 3.6.1 (MIT) with its licence, pinned
  version, npm integrity, and SHA-256 in `web/vendor/VERSIONS.md`.  Mixamo FBX
  retargeting is not supported by this library and remains a follow-up.
- `assets/animations/` contains six original clips (`idle_a`, `idle_b`, `wave`,
  `nod`, `shake`, `tilt`) authored by `tools/make_vrma_clips.py` as procedural
  pose keyframes and exported as VRMA.  They are CC0-1.0, and
  `manifest.json` records source, author, licence, and tags per clip.
- `avatar/vrm_animations.py` validates the manifest: unique names, existing
  files inside the animation directory, and only redistribution-friendly
  SPDX licences.
- `play_motion(name, loops)` works for VRM, `motion_names()` lists the clips,
  `loops=0` repeats forever, and `stop_motion()` fades out.  Clip playback uses
  an `AnimationMixer` with 0.25 s crossfades.
- Per frame the clip sits above the rest pose and below the director's
  additive intent offsets, so moods, blinks, lip sync, cursor gaze, and gestures
  still compose on top.  Missing humanoid bones are skipped and logged.
- Gesture tags matching a clip/tag play the clip; other tags keep the old
  procedural path.  The Live2D `scene1` hotkey stays Live2D-only.
- Tests: manifest/licence rejection, clip tag mapping, `play_motion` contract,
  and a slow Playwright test that a clip moves a bone, skips a missing bone,
  blends intents on top, and returns to the rest pose.  With an infinite clip
  playing, the Qt scenario stays at 60 FPS with 0 long tasks, 0 bounds
  recomputes, and no hover probe storms.

## 2026-12 - VRM Phase 2, Step 15b: VRM performance and stability

VRM mode now stays at 60 FPS while orbiting, zooming, resizing, or hovering,
and a model swap no longer shows a T-pose or waits for the next command to
apply the rest pose.

- Added opt-in performance instrumentation (`EVELYN_VRM_PERF=1` or tray
  **View > Show performance**): load phases, per-frame pose/update/render ms,
  bounds and raycast counts, commands/s, long tasks, WebGL renderer, DPR,
  canvas sizes, and FPS.
- Cached precise world bounds per load/rest-pose change; orbit/resize now only
  re-project eight corners and the heartbeat recompute is gone.
- Hover hit probes are debounced (~120 ms trailing), use projected bounds plus
  nearest bone instead of CPU skinning, stop during drags/orbit/resize, and a
  stale hit can never reject a click.  `setSize` is debounced (~60 ms) with a
  CSS-stretched canvas; pixel ratio/antialias are configurable under `vrm` in
  `avatar.json`.
- Loading keeps the old model visible, applies the rest pose before the new
  model enters the scene, pre-compiles shaders, frames the posed bounds, and
  swaps in one step.  Loader progress reaches the status bubble; large imports
  validate/hash/copy on a worker thread.
- Orbit views coalesce to one command per animation frame and unchanged intent
  frames are not resent.
- Measured on the development machine (Intel Graphics, ANGLE/D3D11, 800x900):
  swap time-to-visible 3389 ms -> 1417 ms; orbit/zoom/resize/hover scenarios
  run at 60 FPS with 0 long tasks, 0 bounds recomputes, and <= 1 raycast per
  2 s of hover.  A slow Playwright swap test asserts the first visible frame is
  already rest-posed and stays put for 30 frames.

## 2026-12 - VRM Phase 2, Step 15: validated model drops, profiles, and hot-swap

The pet now accepts a user's `.vrm` file by drag-and-drop or from the tray,
validates it before use, and swaps models without restarting the app.

- `Pet` accepts VRM drops and the tray gained **Load model...** plus a
  **Recent models** submenu.  `avatar/vrm_models.py` is the trust boundary:
  it checks the GLB magic/container, reads only the JSON chunk, requires the
  `VRM` or `VRMC_vrm` extension, and rejects files over 200 MB.  Nothing from
  the file is executed.
- Accepted files are copied to the gitignored `characters/vrm/<sha1>.vrm`
  library.  Per-model state lives in `<sha1>.profile.json` (also ignored) and
  holds auto-calibration, licence metadata, and the first-load marker.
- The page auto-calibrates framing from the normalized `head`/`hips` bones on
  first load, then reuses the saved framing.  Touch zones now come from a
  WebGL raycast: hit point -> nearest humanoid bone -> `head`, `face`, or
  `shoulders`, replacing the projected bounding-box `hit_test`.
- Hot-swapping disposes the old page model, loads the validated copy with its
  profile, rebuilds `Capabilities`, calls
  `PetCompanion.reload_body_actions(new_caps)`, refreshes moods, and shows a
  status bubble.  First loads also show author, allowed uses, credit
  requirement, and violent/sexual flags.  The last model is written to
  `avatar.json`; recents live in `state/vrm_recent.json`.
- Tests: validator failures (bad magic, missing VRM extension, oversize),
  profile/recent round-trips, a fake-widget swap that rebuilds the prompt and
  moods, throttled raycast-hit caching, and a slow real-MIMI2 Playwright test
  for calibrated head/face/shoulder zones with a skip reason when assets or
  Chromium are missing.

## 2026-12 - VRM Phase 2, Step 14: Evelyn moods, crossfade, and intent composition

The VRM renderer now speaks Evelyn's mood vocabulary instead of raw VRM preset
names, and moods blend with lip sync, blink, gestures, and cursor gaze.

- `config/vrm_moods.json` maps the eleven real Evelyn moods from
  `config/live2d_moods.json` / `config/emotions.yaml` to VRM presets
  (`happy`, `sad`, `angry`, `relaxed`, `surprised`, `neutral`) plus optional
  eye/brow-free head, body, chest, shoulder, and `mouth.smile` intents.  MIMI2
  has every preset used; no custom `Fcl_*` expression is referenced.
- `avatar/vrm_moods.py` validates the map, filters moods by the expressions the
  loaded model really has, composes
  `final[name] = clamp(mood_weight[name] + intent_weight[name], 0, 1)` per
  expression, and eases both mood layers with Live2D's `1 - exp(-4.9*dt)`
  crossfade.  Mood and intent streams never overwrite each other.
- `avatar/vrm_map.py` now accumulates signed expression contributions.  A
  positive smile adds `happy` and subtracts `sad`; a negative smile subtracts
  `happy` and adds `sad`, then the final sum is clamped.  A zero smile leaves a
  mood's `happy: 0.8` intact, and `sad` can never exceed 1.
- `Capabilities.moods` is Evelyn's filtered mood list, the VRM BODY prompt lists
  those moods again, and `reload_emotions()` re-reads the mood file without an
  app restart.
- Tests: pure mood-map/composition/crossfade tests, a five-tick command-stream
  golden, mood-survives-zero-smile, negative-smile, blink-during-mood, reload,
  prompt, and capability tests.  The Live2D goldens are unchanged.

## 2026-12 - VRM Phase 2, Step 13: real capabilities, licence meta, and gated actions

The VRM renderer now reports what the actual file can do and the BODY prompt
only offers markers that model can perform.

- The `loaded` payload from `web/vrm/avatar.js` now includes `vrmVersion`,
  `humanoidBones`, every expression name (presets plus custom, with
  `presetExpressions` / `customExpressions` split out), `hasLookAt`,
  `springBoneCount`, model height, materials, and a `license` block.  The
  licence block carries author(s), commercial usage, redistribution,
  modification, credit notation, and violent/sexual flags.  Both the page and
  `VrmRenderer` log it on load; the UI bubble is Step 15.
- `capabilities_from_loaded()` builds `Capabilities` from that payload.  It
  narrows `intents` to map entries whose bone, expression, or lookAt target
  exists, leaves `raw_params` empty (VRM has no writable raw namespace), and
  keeps `supports_motion_files` false.
- `config/body_actions.json` now declares `requires.expression_any` aliases for
  every fx action, including VRM names such as `Fcl_ALL_Blush`,
  `Fcl_ALL_Tears`, `Fcl_ALL_StarEyes`, and `Fcl_ALL_WhiteEyes`, while keeping
  the Live2D `raw.ParamSwitch*` / expression paths.  Intent and expression
  requirements are alternatives, so Live2D and VRM each use their native
  mechanism.
- The app refreshes capabilities from the live renderer before every prompt and
  parser construction, so the asynchronously loaded VRM model is not stuck with
  the empty startup snapshot.
- Real MIMI2 audit: 14 preset expressions, no custom `Fcl_*` expressions,
  1.84 m tall, 119 spring bones, lookAt present, 21 MToon materials.  Licence:
  author BORI, `personalNonProfit`, redistribution false, modification
  prohibited, credit required, violent false, sexual true.  Its BODY prompt
  therefore lists no fx effects, but keeps look left/right/up/down and gestures
  nod/shake/tilt/wink.
- Tests: a slow Playwright real-file test loads `MIMI2.vrm`, checks the licence
  meta and gated prompt, and skips with a reason when the model or browser is
  absent.  Unit coverage pins the VRM expression aliases, the intent/expression
  alternative, licence logging, and live capability refresh.

## 2026-12 - VRM Phase 2, Step 12c: input, idle gain, 3D look, and view orbit

The VRM path in `run.bat` now receives mouse input, has visible idle motion,
uses a lit 3/4 camera, and can be orbited/zoomed.

- `VrmWidget`, its focus proxy, and its child widgets set
  `WA_TransparentForMouseEvents`, so `Pet` gets hover, clicks, drags, and touch
  zones exactly as it does with Live2D.
- `VrmRenderer` polls the global cursor each tick (`common.cursor_follow`,
  default true; injectable provider for tests), maps it into widget space, and
  feeds the existing eased gaze path. Cursor gaze now moves the head as well as
  the eyes with Live2D's 12°/10° head and 0.5 eye scales.
- `vrm.json` has per-group `idle_gain` (head 60, body 6, chest 6, breath 20).
  Measured over 30 s at liveliness 0.7 with the real `BehaviorState` defaults:
  head bone peak **0.027° -> 1.639°**, neck **0.015° -> 0.883°**, spine
  **0.145° -> 0.867°**, upperChest breath **0.038° -> 0.755°**.
- The camera re-frames from the fresh rest-pose bounds instead of the T-pose
  box. Lighting lowers hemisphere ambient from 2.2 to 0.9, strengthens the
  upper-left-front key, and adds a rim/back light. The loaded event reports all
  **21 MIMI2 materials as MToon** (0 other types).
- The default camera is a 3/4 view (yaw 11°, pitch 3°) with FOV 38°, all
  configurable in `avatar.json` under `vrm.camera`.
- Added the `set_view {yaw,pitch,zoom}` command. Alt/Shift-drag orbits, the
  wheel zooms, and the tray has a View submenu (Front/Left/Back/Right/Reset)
  plus a Turntable toggle. The last view is persisted in `pet_state.json`.
- Added slow screenshot coverage for yaw 0/90/180/270; the five saved views are
  in `READMES/step12c_views/`.

## 2026-12 - VRM Phase 2, Step 12b: animated VRM intent loop

The VRM path now animates in `run.bat` instead of showing a static pose.
`VrmRenderer` owns a `QTimer` at the configured FPS; each tick composes one
intent frame and sends exactly one `set_intents` command.

- Director layer reuses `BehaviorDirector` and the shared `BehaviorState`:
  liveliness, idle/blink, speaking, mood, and its additive/override intents
  match the Live2D path.  Blink reuses `BlinkController` to drive
  `eye.left.open` / `eye.right.open`.
- Timed body actions reuse the configured look/gesture/wink intents and
  Live2D's 0.12 s fade envelope; touch gestures route through
  `BehaviorDirector.touch_gesture()`.
- Lip sync plays the stored envelope against wall-clock time from
  `note_speech_start`, honours `lip_sync_offset_ms`, and drives `mouth.open`
  plus a small mood-coloured `mouth.smile` tint.  When speaking without an
  envelope (or with lip sync off), it reproduces Live2D's random flap: a
  uniform 0.5..0.92 target every 75 ms eased by the 0.30 attack / 0.08 release.
- Cursor gaze is stored and eased into the frame (never sent immediately).
  It matches Live2D's `_tick_cursor` scales: head yaw 12°, head pitch 10°,
  eyes at half of their normalized range.
- `hit_test()` now uses the model's screen-space bounding box, reported by the
  page as a `model_bounds` event after load/resize/rest-pose and in
  `frame_info`.  Skinned-mesh bounds are recomputed from current bone matrices
  so the cached bind-pose box cannot make hit-testing stale.
- Added `tests/test_vrm_animation.py` with a fake clock and widget: one
  command per tick, idle drift, blinks reaching the eye expressions, the mouth
  following and closing after its envelope, and a timed nod returning to rest.

Manual `run.bat` check with `"renderer": "vrm"`:

1. She breathes and sways gently, with occasional blinks.
2. Moving the cursor turns her eyes smoothly toward it.
3. While speaking, her mouth follows the audio envelope and closes after each
   sentence; her head gives a small nod at sentence start.
4. Touch/body-tag reactions (nod, look, wink, touch gestures) move and then
   return to rest instead of snapping or sticking.
5. Clicking her body reacts; clicking transparent space around the model does
   not.

## 2026-12 - VRM Phase 2, Step 12: intent mapping with measured signs

Semantic intents now drive MIMI2's normalized bones, lookAt, and expressions.
Python owns the map; JavaScript only applies the absolute pose on top of the
rest pose each frame.

- Added `src/avatar/vrm_map.py`: a pure-Python translator for
  `config/avatar_maps/vrm.json` that emits normalized-bone offsets (radians),
  lookAt yaw/pitch (degrees), expression weights, and an auto-blink flag.
- Rewrote the map with measured targets: head yaw/pitch/roll split 65/35
  between `head` and `neck`; chest yaw/pitch split 60/40 between `chest` and
  `upperChest`; body on `spine`; shoulders on `leftShoulder`/`rightShoulder`;
  eyes scale normalized intents to ±30°; blink is inverted eye openness;
  breath is a centred upperChest pitch.
- `VrmRenderer.set_intents()` now maps the stream to one absolute `pose`
  payload.  `set_intents` in `vrm_protocol.py` validates that nested payload.
- `web/vrm/avatar.js` applies rest + intent bone offsets, lookAt, and
  intent-owned expression weights before every `vrm.update(dt)`.  Expression
  names that disappear from the next pose are cleared.  It also exposes
  `window.vrmAutoBlinkEnabled`; three-vrm 3.6.1 has no auto-blink API, so the
  guard is future-proof and the state is observable.
- `VrmRenderer.capabilities().intents` is now the intersection of the map and
  the loaded model's actual bones/expressions/lookAt.  Before the `loaded`
  event it is empty, fixing the Step 11 known issue.
- `feed_cursor()` now converts widget pixels to normalized gaze intents; it
  previously sent raw pixel values.
- Added `tests/test_vrm_map.py` and a golden command test in
  `tests/test_vrm_renderer.py`.  `tests/test_vrm_intent_signs.py` measures
  every mapped sign on MIMI2 with Playwright.  The measured table is in
  `READMES/VRM_PHASE1_INVENTORY.md` section 12.
- Example measured deltas: head yaw/pitch/roll ±20° → head vector component
  ±0.342020; body/chest ±8° → ±0.139173; eyes ±0.8 → lookAt direction
  ±0.406737; breath 0→1 moves head forward Y by +0.052354.  Rest-pose arms
  remained down and the intent pose had zero drift after 30 updates.

Known issues still deferred:

- Capability moods remain the raw VRM presets; Step 14 maps Evelyn's moods.
- Lip sync, full mood expressions, and the VRM blink controller are Step 14.
  Step 12 only makes the map, the auto-blink guard, and expression targets
  available.

## 2026-12 - VRM Phase 2, Steps 11-11c: VrmRenderer and rest-pose verification

Step 11 implements the VRM renderer as an `AvatarRenderer`; Step 11c replaces
the screenshot-only check with a numeric one and makes the preview use the
same path as the app.

- Added `src/avatar/vrm_renderer.py`: `VrmRenderer` wraps `VrmWidget`, loads
  the model after the page is ready, implements every `AvatarRenderer`
  method, and sends the configured rest pose when the `loaded` event arrives.
- Added `config/avatar_maps/vrm.json`: intent placeholders plus the rest pose.
  The upper arms use z **-65/+65 degrees** and the lower arms **-8/+8
  degrees**; Python converts them to radians for JS.
- `avatar/factory.py` now builds `vrm -> live2d -> sprite`, and `app.py`
  selects the renderer from `config/avatar.json`.
- `web/vrm/avatar.js` applies the rest pose to **normalized** humanoid bones
  and re-applies it before every `vrm.update(dt)`, so `humanoid.update()` cannot
  overwrite the base pose.
- `tools/vrm_preview.py` now constructs `VrmRenderer` instead of using the bare
  `VrmWidget`, so the preview shows the same rest pose as the app.
- Fixed the Step 11 app wiring found by the Step 11c manual check: `Pet` now
  uses `VrmRenderer.widget` for `setGeometry`, `x`/`y`, and mouse tracking.
  Before this, `run.bat` with `"renderer": "vrm"` crashed with
  `AttributeError: 'VrmRenderer' object has no attribute 'setMouseTracking'`.
- Replaced `test_vrm_rest_pose_screenshot.py` with
  `tests/test_vrm_rest_pose_numeric.py`. It sends the exact `rest_pose`
  command that `VrmRenderer` sends, waits for 8 animation frames, reads
  normalized-bone world positions through `getWorldPosition()`, and calls
  `vrm.update(1/60)` 30 more times. Measured on MIMI2:
  - leftUpperArm `(+0.107221, +1.437727, -0.026347)`
  - leftHand `(+0.278227, +0.994805, -0.026326)`
  - rightUpperArm `(-0.107221, +1.437727, -0.026347)`
  - rightHand `(-0.278227, +0.994805, -0.026326)`
  - vertical drop **0.442922 m** on each side; left hand and left upper arm
    have the same X sign; max drift after 30 updates **0.000e+00 m**.
- Fixed the stale `rest_pose._comment` ("Applied once") to describe the
  actual per-frame re-application.

Known issues deliberately deferred to later steps:

- `VrmRenderer.capabilities()` currently advertises every intent in the map,
  but `web/vrm/avatar.js` ignores `set_intents` until Step 12. Do not treat
  those intents as live yet; Step 12 must make capabilities match the JS.
- The capability moods are the raw VRM preset set
  (`happy/angry/sad/relaxed/surprised/neutral`), not Evelyn's mood vocabulary.
  Step 14 must map the app's moods onto the VRM presets.

Full gate at the end of Step 11c: **1123 passed, 2 skipped, 1 deselected
(slow)** in the project venv.  The slow numeric test passed separately:
**1 passed**, with the numbers above.

## 2026-12 - VRM Phase 2, Step 10: web renderer skeleton

Step 10 adds a standalone WebEngine/three.js VRM renderer.  It is not wired
into the companion loop yet; Step 11 will connect it to the avatar protocol.

- Vendored three.js **0.186.0** and `@pixiv/three-vrm` **3.6.1** in
  `web/vendor/` with their MIT `LICENSE` files and exact SHA-256 hashes in
  `web/vendor/VERSIONS.md`.  three-vrm 3.6.1 declares its peer dependency as
  `three >=0.137` and is developed against three 0.186.0.  There is no CDN.
- Added `web/vrm/index.html` and `web/vrm/avatar.js`: a transparent canvas,
  camera, lights, `GLTFLoader` plus `VRMLoaderPlugin`, automatic framing, and
  a render loop that calls `vrm.update(dt)`.
- Added `src/avatar/vrm_protocol.py`: a pure-Python JSON command/event schema
  with strict validation and no Qt import.  Commands: `load_model`,
  `set_intents`, `set_mood`, `set_expression`, `play_gesture`, `set_frame`,
  `set_fps`, `dispose`.  Events: `ready`, `loaded`, `error`, `hit`,
  `frame_info`.
- Added `src/avatar/vrm_widget.py`: a transparent `QWebEngineView` with a
  `QWebChannel` bridge.  It enables local-file access, keeps remote URLs
  disabled, and emits Qt signals for the protocol events.
- Added `tools/vrm_preview.py`: a frameless, always-on-top transparent preview
  window.  Run `python tools/vrm_preview.py C:\path\to\model.vrm`; Escape
  closes it.
- Added the author-owned `characters/MIMI2.vrm` (VRM 1.0, 22.7 MB) for free
  distribution in this open-source repository.  VRM files are not ignored;
  Step 10b tracks `*.vrm` with Git LFS in `.gitattributes`.
- No new Python dependency was needed: `PySide6` 6.12.0 already pulls in
  `PySide6_WebEngine` 6.12.0.140, and `PySide6.QtWebEngineWidgets` imports
  successfully in the venv.
- Added `tests/test_vrm_protocol.py` (26 tests) covering every command and
  event type, round trips, unknown fields/types, range checks, non-finite
  numbers, and import purity.

Full gate at the end of Step 10: **1086 passed, 2 skipped** in the project venv.

---

## 2026-12 - VRM Phase 1: renderer-agnostic avatar layer

Phase 1 keeps the existing Live2D look and adds the renderer boundary that the
VRM work will implement in Phase 2.  There are no new dependencies.

- Added `src/avatar/`: the `AvatarRenderer` protocol, the `Capabilities`
  dataclass, the semantic intent vocabulary, the Live2D intent/parameter map,
  the renderer factory, and the nested avatar config loader.
- Added capability-aware BODY control.  `build_body_prompt(ba, caps)` and the
  tag parser drop moods, fx, looks, and gestures the loaded renderer cannot
  perform.  `caps=None` keeps the old prompt byte-for-byte.  Action
  requirements use an explicit `requires` block when present, otherwise the
  action's intents, native params, or expression.
- Defined the physics-owned rule: a parameter is physics-owned only when it is
  a physics-rig output and not a legacy-written `_SAFE_PARAMS` parameter.
  Physics-owned parameters are not exposed as writable intents/raw params.
- Moved avatar settings to `config/avatar.json` with nested `common`, `live2d`,
  and `vrm` sections.  The file is created on first write; the committed
  template is `config/avatar.example.json`.  Flat `config/live2d.json` remains
  a read-only fallback and is converted in memory.  Release staging never ships
  a user `avatar.json`.
- The drag-physics inertia overlay remains Live2D-only; VRM will own its
  spring-bone behaviour in Phase 2.
- "Reload personality" now reloads `config/body_actions.json` without a
  restart.  The cached action table is dropped, exp3 expression references are
  re-expanded, the BODY prompt is rebuilt from the current capabilities, and
  the next reply's parser uses the new action set.
  `PetCompanion.reload_body_actions(caps)` is the Phase 2 model-swap entry
  point.

Intentional visual changes from the intent/action audit:

- `look:up` now uses positive `ParamEyeBallY`; `look:down` uses negative.
- `wink:left` and `wink:right` are anatomical character sides, matching the
  intent vocabulary and VRM's `blinkLeft` / `blinkRight`.
- No other visible Live2D behaviour was intentionally changed.

Full gate at the end of Phase 1: **1060 passed, 2 skipped** in the project venv.

---

# WIFE - AI Voice Companion (historical)

A desktop AI companion with voice input, cloud LLM, TTS, persistent memory, and a desktop pet GUI.

---

## Quick Start

| Mode | Command | Launcher |
|------|---------|----------|
| GUI desktop pet (400 px) | `python src/app.py` | `run_gui.bat` |
| GUI desktop pet (500 px) | `python src/app.py --size 500` | `run_gui_large.bat` |
| CLI terminal | `python src/she.py` | `run_cli.bat` |

---

## Setup

### 1 — Install dependencies

```bash
pip install -r requirements.txt
```

For Windows audio ducking (lowers other app volumes while she speaks):
```bash
pip install pycaw
```

For neural always-on wake word (optional):
```bash
pip install openwakeword
```

### 2 — API keys

Edit `.env`:
```
FISH_API_KEY=your_fish_audio_key
GEMINI_API_KEY=your_gemini_key
```

- Fish Audio: https://fish.audio/
- Gemini: https://aistudio.google.com/apikey

### 3 — Customise the character

Edit `config/personality.json` — all settings are documented in the file.
Hot-reload at runtime with `/reload` (CLI) or right-click → Reload personality (GUI).

---

## Project Structure

```
WIFE/
├── src/
│   ├── app.py              GUI desktop pet
│   ├── she.py              CLI companion
│   └── core/
│       ├── config.py       Configuration + validation + logging
│       ├── model.py        Gemini / Ollama LLM interface
│       ├── audio.py        TTS synthesis, caching, ducking
│       ├── recording.py    VAD recording, interrupt monitor, wake word
│       └── memory.py       Episodic log, relationship tracker, facts
├── config/
│   ├── personality.json    Character definition (edit this)
│   ├── memory.json         Flat memory facts (auto-managed)
│   ├── relationship.json   Closeness score (auto-managed)
│   └── episodes/           Daily conversation logs (auto-created)
│       ├── 2026-10-09.json
│       └── summaries.json
├── characters/
│   └── marin/              Character art (PNG / GIF)
│       ├── idle.png
│       ├── joyful.png      (add any mood name from personality.json)
│       └── ...
├── logs/
│   └── wife.log            Rotating log file (auto-created)
├── .env                    API keys
└── requirements.txt
```

---

## Features

### Voice Input
- Auto VAD (voice activity detection) — starts and stops automatically
- Per-turn noise recalibration — adapts to changing ambient noise
- Interrupt detection — she stops mid-sentence when you start talking
- Wake word — say "Hey Marin" to activate (set `wake_word_enabled: true`)
  - Uses `openwakeword` if installed, falls back to Whisper keyword matching

### LLM
- **Gemini Cloud** (default) - fast cloud inference
- **Ollama** fallback - local self-hosted models
- Streaming with incremental TTS — first sentence plays before the rest is generated
- Context summarisation — old history is compressed to bullet points, not dropped
- Graceful error messages — API failures return an in-character response

### TTS & Audio
- Fish Audio with voice cloning
- Emotion-aware TTS — mood tag from LLM applies tone to synthesis
- Voice speed control — `/speed 0.75` to `2.0`
- Audio ducking — lowers other Windows app volumes while she speaks (requires `pycaw`)
- LRU cache — repeated phrases play from cache instantly

### Memory
- **Flat facts** — `/remember` to store, `/forget` to clear
- **Episodic log** — every turn saved to `config/episodes/YYYY-MM-DD.json`
- **Daily summaries** — old episodes compressed and injected into system prompt
- **Relationship progression** — closeness score increments each turn; unlocks new behaviour tiers defined in `personality.json`

### GUI
- Animated GIF / PNG character art with automatic fallback
- Mood crossfade — smooth transition between emotion sprites
- Typing indicator — pulsing `...` animation while Gemini generates
- Right-click context menu — volume, speed, reload personality, stats
- Speech bubble flips — moves below the pet if she's near the top of the screen
- System tray — show/hide, mute, quit
- Tray notifications — balloon when she sends a proactive message
- Proactive messages — she talks to you after N minutes of silence

---

## CLI Commands

| Command | Description |
|---------|-------------|
| Enter | Record voice |
| text + Enter | Send text |
| `/remember <fact>` | Save a fact to memory |
| `/forget` | Clear all memory facts |
| `/mute` | Toggle voice on/off |
| `/volume 0.7` | Set playback volume (0.0–1.0) |
| `/speed 1.0` | Set TTS speed (0.5–2.0) |
| `/reload` | Hot-reload `personality.json` |
| `/stats` | Show token, memory, relationship stats |
| `/t 20` | Change max recording duration (seconds) |
| `/quit` | Exit |

---

## personality.json Reference

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | Character name |
| `system_prompt` | string or list | LLM instructions |
| `greeting` | string | Startup message |
| `temperature` | float 0–2 | LLM creativity |
| `max_reply_length` | int | Max characters per reply |
| `max_tokens` | int | Max LLM output tokens |
| `repeat_penalty` | float | Reduces repetition (Ollama only) |
| `stop` | list | Stop sequences |
| `mood_tags` | bool | `true` = LLM prefixes `[mood]` |
| `moods` | list | Available mood names |
| `emotion_template` | string or null | Format: `"{mood}: {text}"` |
| `voice_speed` | float 0.5–2.0 | TTS playback speed |
| `audio_ducking_enabled` | bool | Lower other app volumes |
| `audio_ducking_volume` | float 0–1 | Target duck level |
| `wake_word_enabled` | bool | Enable always-on listening |
| `wake_word` | string | Phrase to listen for |
| `closeness_enabled` | bool | Enable relationship progression |
| `closeness_tiers` | object | `{"0": "hint", "30": "hint", ...}` |
| `summarize_after` | int | Compress history after N messages |
| `proactive_enabled` | bool | Enable idle messages |
| `proactive_idle_minutes` | int | Minutes of silence before firing |
| `proactive_messages` | list | Pool of messages to pick from |
| `proactive_generate` | bool | `true` = LLM builds context-aware proactive messages |
| `auto_extract_facts` | bool | `true` = auto-learn durable facts about the user |
| `max_memory_facts` | int | Max stored facts injected into each prompt |
| `gentle_missed` | bool | `true` = speak a sorry phrase when input is missed |

---

## Character Art

Place PNG or GIF files in `characters/<name>/`:

```
idle.png          (or idle.gif — animated idle recommended!)
joyful.png
sad.png
excited.png
embarrassed.png
angry.png
surprised.png
curious.png
relaxed.png
joyful_open.png   (optional: mouth-open variant for lip sync)
```

Missing moods fall back to `idle`. Missing `idle` falls back to a drawn placeholder.

---

## Whisper Presets

See `WHISPER_PRESETS.py` for fast / balanced / quality / GPU configurations.
Edit the `whisper_*` fields in `src/core/config.py` to change them.

| Preset | Model | Beam | Speed | Accuracy |
|--------|-------|------|-------|----------|
| Fast | base | 1 | ~0.5s | 85% |
| Balanced (default) | small | 5 | ~1.5s | 92% |
| Quality | medium | 7 | ~3s | 95% |
| Maximum | large | 10 | ~6s | 98% |

---

## Troubleshooting

**`GEMINI_API_KEY not found`** — add your key to `.env`

**`Voice failed`** — check `FISH_API_KEY` in `.env` and your internet connection

**`Recording failed`** — check microphone permissions:
```python
import sounddevice as sd; print(sd.query_devices())
```

**`No audio ducking`** — install pycaw: `pip install pycaw`

**Switching to local Ollama** — in `src/core/config.py`:
```python
self.llm_provider = "ollama"
self.local_model  = "your-model:latest"
```
Then run `ollama serve` before launching.

**Wake word not triggering** — install openwakeword: `pip install openwakeword`
Or leave it uninstalled for Whisper-based keyword matching (slightly slower).

---

## Vector Memory (Feature 2)

Marin can remember things **semantically**: facts about you and older conversation
summaries are embedded and stored locally, and the most relevant ones are pulled
back into the prompt each turn -- so she can recall the *right* thing without the
fact list growing unbounded.

**Disabled by default.** With it off, nothing is imported, written, or injected,
and the companion behaves exactly as before.

### Configuration -- `config/memory.yaml`

```yaml
enabled: false              # master switch
path: "memory_store"        # on-disk store, relative to the project root
collection: "marin_memories"
embedding: "default"        # "default" = ONNX all-MiniLM-L6-v2 (downloads ~80 MB once)
                            # "hash"    = offline hashed bag-of-words (no download)
top_k: 4                    # how many relevant memories to inject per turn
max_distance: null          # optional: drop hits farther than this (e.g. 1.0)
telemetry: false            # chromadb anonymised telemetry -- keep off
```

### Setup
1. Install the dependency: `.venv\Scripts\pip install chromadb`
2. Set `enabled: true` in `config/memory.yaml`.
3. Seed the store from your existing facts:

   ```
   .venv\Scripts\python.exe src\memory\migrate.py
   ```

   (idempotent -- safe to re-run; it will not duplicate anything.)

New facts (auto-extracted each turn, or `/remember`) and daily summaries are
added to the store automatically as they happen.

### How it works
- **Injection point:** `MemoryManager.build_context_block(query=...)` appends a
  `Relevant context from past conversations:` block. Memories already shown in
  the flat fact list are not repeated.
- **Backends:** `default` uses chromadb's bundled ONNX MiniLM (semantic, small,
  one-time download cached at `~/.cache/chroma`); `hash` is a dependency-free,
  fully-offline hashed bag-of-words (lower quality, no download).
- **Failure-safe:** if chromadb is missing or the store cannot initialise, the
  feature silently degrades to a no-op -- the companion still runs.

### Notes / limitations
- chromadb is a fairly heavy dependency (grpcio, kubernetes, opentelemetry,
  uvicorn...). It is only imported when enabled.
- The store lives in `memory_store/` (git-ignored). Back it up to keep her memories.
- Switching `embedding` backends should be followed by a re-migration.

---

## Emotion Expressions (Feature 3)

Marin's mood already drives a Live2D expression (e.g. `joyful` -> blush, `love`
-> heart-eyes) through the renderer's `SetExpression` path. **Feature 3 moves that
mapping out of hard-coded Python and into a config file** so you can tune it
without editing code.

> This is not a second expression system -- the renderer still owns and calls
> `SetExpression()` / `ResetExpression()`. The config only supplies the mapping.

### Configuration -- `config/emotions.yaml`

```yaml
enabled: true               # false = no expressions at all (mood params still apply)

# .exp3.json files to register: "filename" -> lookup key
expressions:
  "脸红.exp3.json":   blush
  "星星眼.exp3.json": star_eyes
  # ... (see file for the full list)

# mood -> expression key, or null for none
mood_expressions:
  joyful:      blush
  excited:     star_eyes
  embarrassed: blush
  sad:         tears
  angry:       angry
  love:        heart_eyes
  aroused:     blush
  idle:        null
  surprised:   null
  curious:     null
  relaxed:     null
```

- **Merged over built-in defaults:** list only what you want to change. A mood set
  to `null` means "no expression"; a file entry set to `null` is unregistered.
- The shipped values **reproduce the built-in behaviour exactly**, so nothing
  changes until you edit the file.
- Files that are absent from `characters/<name>/live2d/` are skipped silently.
- Moods still change the face through `config/live2d_moods.json` (parameter maps);
  `enabled: false` only turns off the `.exp3.json` expression layer.

### Applying changes
Edit `config/emotions.yaml`, then **right-click Marin -> Reload** to re-read it
without restarting.

---

## On-Demand Screen Vision (Feature 4)

Press a hotkey and Marin takes a single look at your screen, so you can ask her
about what is in front of you.

> **Off by default.** Enable it with `enabled: true` in `config/vision.yaml`.
> Nothing is ever captured unless you press the hotkey.

### How it works
1. Press the hotkey (default **`ctrl+alt+s`**). Marin grabs **one** frame.
2. The frame is held **in memory only** and expires after `ttl_seconds`.
3. Your next message carries the picture — she looks then (no surprise LLM call
   on the keypress itself).
4. A status message flashes and **one line is logged per capture**, so you always
   know when she looked.

### Scope and privacy
- Captures the **work area (taskbar excluded) of the monitor containing the
  active window** — never the merged multi-monitor desktop.
- `mode: monitor` grabs that whole monitor; `mode: active_window` grabs just the
  active window, clipped to that monitor.
- **No screenshots are written to disk, ever** — encoding happens in RAM and the
  buffer is dropped when it expires or is used.
- Capture is **on demand only** — there is no continuous or background capture.

### Configuration — `config/vision.yaml`
```yaml
enabled: false
hotkey: "ctrl+alt+s"       # not ctrl+shift+s (that is scene1_hotkey)
mode: "monitor"            # "monitor" | "active_window"
ttl_seconds: 30            # how long a capture stays armed
vision_model: ""           # "" = reuse the normal chat model
max_width: 1280            # downscale wide captures (0 = off)
indicator: true            # flash a status message + log per capture
```

### Model requirement
Screen vision needs a **multimodal** model. The default backends
(`gemini_model` / `local_model` in `src/core/config.py`) may be text-only, so set
`vision_model` to a model that accepts images (for example an Ollama vision
model, or a multimodal Gemini model) — otherwise the provider will reject the
request and the turn falls back to Marin's usual error message.

### Notes
- The hotkey is checked at startup against every other configured hotkey
  (`--hotkey`, `scene1_hotkey`, this one); a conflict is logged and shown in the
  status bubble.
- `full_screen` is accepted as an alias for `monitor` (older docs).
- Requires `mss` and `pillow` (already in `requirements.txt`; `mss` is pure
  Python).

---

## Text Input (Feature 5 / 8B)

Type to her whenever you don't feel like talking - without giving up voice.

### How to use it (inline bubble input - the default)
- **The speech bubble IS the text box.** While she is silent the bubble shows an
  input with a placeholder; tap it, type, press **Enter** to send. `Esc` clears
  the line.
- The moment she starts speaking the input disappears and the same slot becomes
  her speech bubble; the input comes back only once her TTS has actually
  finished — plus a short grace period (`return_delay`, default 2 seconds) —
  never while she's still talking.
- Tapping her visible bubble swaps straight back to the input - but never while
  she is mid-sentence (her words are never wiped).
- Your typed message echoes in the bubble (`...`) and then becomes her reply:
  the bubble is the conversation.
- **Right-click menu / tray entry / hotkey** (default `ctrl+t`) focus the same
  inline input. There is no separate window any more.
- `mode: window` restores the original separate dialog, exactly as it shipped.

### Mixing typing and talking
A typed message runs through the **same pipeline as a voice turn**: commands
(`open spotify`, ...), conversation history, long-term memory, mood/expression
and the spoken reply all behave identically. Typed and spoken turns share one
conversation, so you can freely alternate between them.

- Voice is **unchanged** - the talk hotkey (`--hotkey`, default `F9`), click-to-
  talk and the wake word all keep working.
- A typed turn is ignored while she's mid-turn (you'll see a short note) so
  replies never interleave.
- If a screen capture is armed (Feature 4), a typed message can carry it too.

### Configuration - `config/text_input.yaml`
```yaml
enabled: true                 # false removes the input AND the menu entries
mode: inline                  # inline = in-bubble input | window = old dialog
menu_label: "..."             # right-click / tray entry label
placeholder: "..."            # separate-dialog prompt (mode: window only)
inline_placeholder: "Type here... Enter to send"   # inside the bubble
return_delay: 2.0              # input waits this long after her TTS ends
hotkey: "ctrl+t"              # focuses the inline input (also collision-checked)
```
Input is whitespace-normalised and capped at 1000 characters before it is sent.

Limits: single-line input; in inline mode the bubble no longer auto-hides (it
rests as the input); drag the pet by the face, not by the input; `mode`,
`hotkey` and `return_delay` are read at startup, so restart after editing them.

---

## Emotion Style Detection (Feature 6)

Reads the user's **last message** and appends a short scene-mood block to the
system prompt so the character can calibrate her delivery: sarcasm, joy, sadness,
anger, fear, confusion, disgust, calm, interest, boredom and sympathy, plus
hybrids (melancholy, anxious, bittersweet, disappointment, aggravation,
ambivalent).

- **Safety first:** a boundary phrase ("please stop", "leave me alone",
  "that's too far", ...) wins over every other match and tells her to halt the
  thread, acknowledge plainly, and give space.
- **Negation-aware:** "I'm not happy" does not read as joy; "I couldn't be
  happier" does.
- **Word-boundary matching:** "I made a cake" is not anger; "saddle" is not sad.
- Framed as **the user's tone** ("calibrate, don't mirror") so it never overrides
  the character's identity.
- At most 3 styles; direct antonyms are suppressed.

### Configuration - `config/emotion_styles.json`
```json
{
  "enabled": true,
  "max_styles": 3,
  "append_neutral": false,
  "safety": [],
  "hybrids": [],
  "emotions": [],
  "antonyms": {},
  "idioms": []
}
```

Set `enabled: false` to disable it. `append_neutral: true` adds a "Neutral" line
on every turn (off by default to save prompt tokens). The file hot-reloads on
change; no restart needed.

Limits: keyword-based (not an LLM classifier), English-only, and it only looks at
the message you just sent - not the whole scene.

---

## Sound Scripts (Feature 7)

When a message reads as intimate, a **sound-guidance block** is injected into the
system prompt so replies mix dialogue with onomatopoeia (breath, pleasure,
involuntary sound) instead of narration. Delivered as spoken text - the TTS says
`nnh`, `haahh~`, `mmh~`.

- **Triggered, not permanent:** hard patterns (explicit anatomy, acts, moaning,
  orgasm) arm it immediately; soft/ambiguous words (`kiss`, `wet`, `on the bed`,
  `harder`) need `soft_threshold` of them. It then **lingers `linger_turns`**
  ordinary turns and expires silently.
- **A boundary clears it at once** (Feature 6's `Boundary` match wins), so the
  sound script never survives the user pulling back.
- **Voice-first rewrite:** no narration, no asterisks, no stage directions - only
  words she says with sounds woven in. The four notation symbols (`~` `♥` `♡`
  `♪`) are allowed in the bubble but are **stripped from the spoken text** by
  `clean_for_speech`, so the engine never reads "heart" aloud.
- Not injected when the user's message is neutral, or when the feature is off.

### Configuration - `config/sound_scripts.json`
```json
{
  "enabled": true,
  "linger_turns": 4,
  "soft_threshold": 2,
  "trigger_patterns": [],
  "context_patterns": [],
  "state_line": "Currently engaged in intimate activity.",
  "system_note": "[SYSTEM NOTE: ...]"
}
```

Set `enabled: false` to disable it (any armed window is cleared too). The file
hot-reloads on change.

Limits: keyword/regex based, English-only, per-message - it does not track scene
continuity, and a word like `harder` still needs a second soft word to count.

---

## Mood-Driven Delivery (Feature 8)

The reply mood used to reach only the face (`live2d_moods.json`) and the
expression layer (Feature 3). Now it also shapes **how she speaks and moves**:

- **Prosody** - each mood scales TTS speed on top of the base `voice_speed`
  (`excited` 1.10x, `joyful` 1.05x, `sad` 0.90x, `aroused` 0.90x ...), clamped
  to the existing 0.5-2.0 range. Applied **per sentence**, so a mid-reply mood
  change slows only that stretch, and the TTS cache key includes the effective
  speed (two speeds of one sentence never share a cached clip).
- **Interjections** - a short spoken lead-in (`"Ha!"`, `"Nn...!"`, `"Oh?"`)
  prepended to the **first spoken line** of a reply, gated by `cooldown_turns`
  (default: one every 3 replies) and `chance`. Injected at speak time, so the
  bubble and the voice hear it while history/memory keep the model's original
  text.
- **Gesture fallback** - opt-in. Set `gesture` on a mood and, when the reply
  itself emitted no gesture/wink tag, one is appended (max 1 per reply, never
  past the parser's 4-tag budget). Shipped `null` for every mood so the
  model's own `[gesture:...]` tags keep priority.

### Configuration - `config/mood_delivery.json`
```json
{
  "enabled": true,
  "cooldown_turns": 3,
  "chance": 1.0,
  "moods": {
    "excited": { "speed": 1.10, "interjections": ["Yes!", "Oh,"], "gesture": null },
    "sad":     { "speed": 0.90, "interjections": ["...Mm.", "Oh,"], "gesture": null }
  }
}
```

`gesture` accepts an enabled name from `config/body_actions.json`
(`nod` / `shake` / `tilt`; `wink` is rejected there and needs a side). Set
`enabled: false` and the speed table goes empty and nothing is injected -
exactly the pre-Feature-8 behaviour. The file hot-reloads on change (no
restart); the speed table is re-read per sentence via an mtime-cached config.

Limits: keyed to the 10 canonical moods (extra keys work but ship unlisted);
interjections apply to streamed replies only - greetings, proactive lines and
fallbacks carry no mood tag and are untouched.


## Real SFX Audio (Feature 12, removed in Step 23)

Turns the Feature 7 sound-script symbols (`~ ♥ ♡ ♪`) and onomatopoeia
(`mwah`, `slurp`, `gasp`...) from silent bubble-only decoration into real
sound clips: when a sentence's TTS audio starts, one matching clip plays with
it - in sync with the bubble reveal, stopped on interruption.

### How to use it
1. Drop short clips into `assets/sfx/`, named `<stem><digits>.<ext>`
   (`breath_1.wav`, `breath2.ogg`, `heart_01.mp3`; wav/ogg/mp3/flac).
2. Nothing else - `config/sfx.yaml` ships with a symbol mapping that matches
   the Feature 7 prompt semantics:
   `♥` -> heart, `♡` -> tender, `♪` -> giggle, `~` -> breath;
   plus onomatopoeia regexes -> `kiss` / `suck` / `gasp`.
3. Multiple stems per category = one is picked at random. One clip per
   sentence at most, same category not repeated inside `cooldown` (2 s), any
   two clips separated by at least `gap` (0.4 s).

### Safety rails
- **No clips = no behaviour change.** Missing folder, bad file name, disabled
  config or a headless run silently degrade to the exact pre-SFX experience -
  the TTS pipeline is never touched (playback failures are logged and skipped).
- `enabled: false` in `config/sfx.yaml` removes everything instantly.
- The config hot-reloads on change; the clip folder list is scanned once per
  launch (add clips and restart once).
- Clips are user-provided, never shipped - keep them local, legal and
  consistent with the persona (adult, consensual - Eve is 34).

### Configuration - `config/sfx.yaml`
```yaml
enabled: true              # false = the feature is completely inert
folder: assets/sfx         # where to look for <stem><digits>.<ext> clips
volume: 0.5                # clip volume 0.0-1.0 (TTS volume is separate)
cooldown: 2.0              # seconds between two plays of the same category
gap: 0.4                   # min seconds between ANY two clips
max_per_sentence: 4        # cap on distinct triggers matched per sentence
triggers:                  # marker -> candidate clip stems
  "♥": [heart]
  "♡": [tender]
  "♪": [giggle]
  "~": [breath]
words:                     # onomatopoeia regex -> stems
  "mwah|mmwah|smooch": [kiss]
  "slurp|schlick|schlrp": [suck]
```

Limits: detection is textual (the same symbols the bubble shows) - there is no
semantic mood classifier; one clip max per sentence means you will not hear
every marker of a dense reply; the folder listing needs a restart after you
add/rename clips.




## Touch Reactions (Feature 13)

Poking and petting. Her Live2D body now has three touch zones - head, face
(cheeks), shoulders - and ONLY those three by design (no chest, nothing below
the waist). Zones live in model space, so they follow face resize (Ctrl+wheel),
model zoom (Alt+wheel) and pan (Alt/Shift+drag).

### Inputs
- **Quick click** - unchanged: hits her face via the Live2D hit-test and starts
  a talk turn (`click_action: talk`).
- **Ctrl+click on any zone** - a poke.
- **Press held still on the head zone for 0.6 s** - a pat. Move more than
  `cancel_px` (6 px) and the press becomes the ordinary window drag instead.
- Alt/Shift+drag pan and every existing modifier behaviour are untouched; a
  disabled feature never touches the input stack at all.
- Hovering the head shows an open-hand cursor.

### Reactions (escalating)
- Pokes: surprised (quick eye widen + head pull-back) -> playful protest
  (shake) -> shrug off (tilt). The poke counter decays with a ~15 s half-life.
- Pats: soft smile + contentment (eyes slowly soften toward closed + a small
  lean into it) -> blush -> a playful "okay, that's enough" followed by a short
  lockout. Pat credit accumulates (~30 s half-life) with how long she is held.
- Behaviour state matters: a sad valence makes pats warm her up sooner; a
  tired/low-arousal state makes her push back on pokes sooner.
- While she is SPEAKING a poke may only produce a small startle - her audio is
  never interrupted. While the mic records, all touch reactions are ignored.
  Proactive DND disables the feature entirely.

### Spoken reactions
Reactions can also be spoken (	ouch_voice: true): line pools in
config/touch_reactions.json by reaction and closeness tier (cold/warm/close,
warm_at 60 / close_at 120), PG-13, playful, never suggestive, never
reproachful. Rate-limited: at least 10 s between spoken reactions, hourly cap.
Lines go through Speaker.say() (the TTSCache keeps repeats cheap) with a
per-reaction mood tag. There is **no LLM call** - 	ouch_llm_reaction stays
false and is not wired to anything in this build.

### Debug + calibration
- Right-click menu on the pet: "Show touch zones (debug)" draws the zones over
  the model (they follow zoom/pan live). Zone starting points are guesses -
  calibrate them here first. If zones drift opposite to the model while you
  Alt+wheel, flip zoom_invert in the config (the app's pan formula and the
  preview tool's disagree on zoom direction).
- 	ools/live2d_preview.py has the same overlay plus editing: Z toggles,
  wheel selects, drag moves, [/] width, ,/. height, X saves the zones
  back into config/touch_reactions.json (only zones is written; the rest
  of the file is preserved).

### Files
- config/touch_reactions.json - everything: zones, thresholds, escalation,
  spoken pools, all toggles (enabled, 	ouch_voice, 	ouch_llm_reaction).
- src/core/touch.py - pure zone transform + input classifier (fake clock).
- src/touch_reactions.py - pure gating, escalation state machine, spoken
  pools + voice rate limiter.
- src/behavior_director.py - the two new procedural gestures (content,
  startle), written only into whitelisted director params (no physics
  params, no ParamSwitch10/11/21 ever).
- body_log: every press, classification, reaction and spoken line is logged
  with the [touch] prefix when ody_log: true in config/live2d.json.

---

## Drag Physics (Feature 14)

The model ships a full Cubism physics rig (physics3.json - 196 outputs for
hair, fringe, clothes, skirt, ears, chest). But its INPUTS are model
*parameters* (`ParamFaceAngleX`, `ParamChestAngleX`,
`ParamBodyAngleZ0`, `ParamBreath`...), never her screen position - so
until now, dragging her (Alt/Shift+drag pans the model, plain drag moves the
pet) left the hair perfectly still.

This adds an **inertia overlay** on top of the SDK's own physics:
- the *acceleration* of her body on screen (window drag + model pan) drives
  a spring-damper per parameter,
- the resulting offset is ADDED to the engine's value after `model.Update()`
  - the SDK's breathing and head-sway physics stay the base,
- steady movement does not swing anything; starts, stops and shakes do,
- on release the hair overshoots and settles back to rest.

### Configuration - config/drag_physics.json
```
{
  "enabled": true,              // false = the whole feature is inert
  "window_drag_gain": 0.8,      // how strongly dragging the pet drives it
  "model_drag_gain": 1.0,       // how strongly panning the model drives it
  "accel_smoothing": 0.6,       // smoothing of the measured acceleration
  "max_accel": 800.0,           // px/s^2 clamp
  "deadzone_px": 0.75,          // sub-pixel jitter never moves anything
  "stiffness": 14.0,            // spring constant (1/s^2) - lower = slower
  "damping": 5.0,               // damping (1/s) - 1.0 ratio = no overshoot
  "max_offset": 4.0,            // per-parameter clamp (param units)
  "sign": -1.0,                 // -1 = the hair lags behind the motion
  "gain_scale": 0.5,            // global strength multiplier (all groups)
  "groups": { "hair_side": {"axis": "x", "gain": 0.008, "params": [...]}, ... }
}
```
Groups: `hair_side` / `hair_vert` (side + vertical swing), `fringe`,
`clothes`, `skirt`, `ears`, `body` (a light chest deformation). Each
group has its own axis (`x`/`y`) and gain; a gain of `0` disables one
group. The parameter names are the rig's own outputs - swap the model and
they have to match the new rig.

The shipped gains are deliberately split: the big hair mass is cut down hard
(`hair_side` 0.008, `hair_vert` 0.006) while the smaller parts keep a little
life (`fringe` 0.025, `clothes` 0.020, `skirt` 0.018, `ears` 0.013,
`body` 0.008) - so the fringe currently moves the most. `gain_scale` (0.5)
halves every group at once: set it to 1.0 for twice the current strength,
2.0 for four times.

**Why the gains are small:** the spring's equilibrium is `drive / stiffness`,
so a gain large enough to slam the offset into `max_offset` inside a single
frame is what makes the hair *twitch* instead of sway. The shipped values
give a lazy, heavy swing: ~0.3 s to build up, ~1 s to settle, one soft
overshoot. Raise `gain_scale` (or a single group's gain) for more swing,
lower `stiffness` for a lazier one.

### Notes
- The overlay only ADDS to the soft outputs; it never writes the rig's input
  parameters (no `ParamFaceAngleX`/`ParamChestAngleX`/`ParamBodyAngle*`).
- The write is additive, so it cannot double-count and the SDK's physics
  engine keeps full ownership of those parameters.
- Right-click menu: "🧣 Drag physics: on/off" is a runtime switch; the config
  file stays the default.
- Tune the feel with `stiffness` (snappier = higher), `damping` (lower =
  more swing) and `gain` per group.

---

## Model Frame & Free Window Size (Feature 15)

Until now the model's on-screen size was derived from the window: the app
guessed px_per_unit = face_size / (2 * model_scale) while the preview tool
used width / 2 * scale - two opposite conventions for the same thing.  So
panning was slippery, resizing the window silently re-framed the model, and
the touch zones needed an nchor + zoom_invert calibration hack.

### The frame
A **frame** is a rectangle in MODEL space (the same space the touch zones and
the physics rig live in) that the face square shows:

`json
"face": { "size": 400, "frame": { "x": 12.3, "y": 40.1, "w": 24.0, "h": 24.0 } }
`

* **window size** -> only changes how many pixels the frame occupies,
* **model zoom** -> the frame's size,
* **model pan** -> the frame's position,
* the frame **survives a window resize** - the same model region stays
  visible, it just gets more (or fewer) pixels.

The frame is not guessed: the widget measures the runtime
(GetCanvasSize + GetCanvasSizePixel) for the exact pixels-per-model-unit,
and converts the frame into the scale/offset the SDK needs.  Panning now
follows the cursor exactly, and the app and the preview tool finally agree.

### Free window size
Four ways, all continuous (any pixel size, no 5% jumps):
* **drag the margin** - the empty strip beside the model square is an
  invisible resize handle (like a normal window border): grab it and drag.
  The cursor turns into a horizontal resize arrow when you are on it.
* **Ctrl+wheel** - 2% per notch, any size inside the limits.
* **"Face size" -> "Set size..."** - type the exact pixel size.
* **the presets** in the "Face size" menu, plus a **pet size slider** in the
  frame editor (preview tool).

### A tall window (vertical crop)
The window is a **rectangle**, not a square: the width is the size you pick
("face size"), and the **height follows the model frame's aspect**.  A taller
frame therefore means a taller window - and a taller window crops her body
vertically instead of showing more of her.  She is never stretched: the
frame's width always fills the window's width and the excess height is
cropped around the centre.

To change the shape, edit the frame's height in the frame editor (drag the
corner handle) - the running pet picks the change up live (it polls
`config/live2d.json`) and its window becomes taller/shorter immediately.

The size is a per-machine override (config/pet_state.json), the
frame is global (config/live2d.json).

### The frame editor
* Right-click the pet -> "Face size" -> **"Model frame..."** (it launches
  `tools/live2d_preview.py`).
* In the preview: **F** toggles frame mode - the canvas then shows exactly
  what the pet's window shows (same aspect, so a tall frame really is a
  tall window).  Drag = move the frame, the bottom-right corner = change its
  height (the vertical crop), wheel = zoom, "Save frame" writes
  config/live2d.json.
* The same panel has a **pet width slider** (writes config/pet_state.json).
* "Reset model frame" (pet menu) restores the default framing.

### The preview tool (tools/live2d_preview.py)
Three modes, one canvas, shown in the status bar:
* **free look** (default) - the sliders and the mouse drive the model
  directly (scale / offset = the "default framing" the pet resets to),
* **zones** [Z] - drag the touch zones on the model (they are stored in
  model units, so they stick to her body),
* **frame** [F] - drag the model frame.

The two editors are mutually exclusive (they share the canvas), and the
legacy framing sliders are disabled in frame mode because the frame is what
the pet actually uses.  The right panel is scrollable - there are seven
groups, and they do not fit into a 600 px tall window.

### Touch zones follow
The zones are now **frame-relative** by default (fractions of the visible
frame), so they are correct without any calibration.  Once you place them on
the model in the preview (zones mode), they are stored as absolute model
units (zones_relative: false) and stick to her body when the model is
panned or re-framed.  The old nchor key is obsolete and ignored.

---
---






# COMPANION-
#   C O M A P A N I O N - 
 
 
# Features 16-19: time-awareness, her own life, threads, interruption

## Feature 16 - Time-awareness (config/circadian.yaml)
She now knows the hour and what it means *for her*. Two hooks:
- a slow bias on her valence/arousal/engagement (applied from the pet's
  tick every ~5 s; half-life decay means it settles in over minutes), and
- a line in the system prompt so her words carry it too (a few short
  tiers: late night / dawn / daytime / evening, weekday and weekend
  variants; subject to `weekend_days` in the YAML).
`enabled: false` restores today's behaviour exactly (zero bias). Tiers
wrap past midnight (start 23, end 5). The same read replaces the
hand-rolled "time_hint" in generated proactive messages.

## Feature 17 - Her own life (config/agenda.yaml)
Evelyn has a day: weekday writing/editing blocks, meals, a wind-down,
looser weekend blocks. Two hooks:
- the system prompt always says what she is (or isn't) in the middle of
  ("...about 90 min left on 'deep writing'"), plus her free-time flavour,
- when the idle timer fires she sometimes opens with a small excuse
  about the running block ("Give me a sec - I'm right in the middle of
  ...") instead of a lonely line. Rate-limited: only busy kinds, at most
  N excuses per block, never twice within `min_excuse_gap_s`.
`enabled: false` and her day is permanently open.

## Feature 18 - Dangling topics (config/threads.yaml)
The "people follow up" feature. After some turns her companion quietly
asks the model whether the user mentioned anything with a definite
outcome LATER (appointments, deadlines, interviews...). The topic goes
to `config/threads_state.json`; at most ONE check-in per day, only once
each thread is older than `min_age_hours` (default 6 h) and younger
than `ttl_hours` (96 h); oldest first; never repeated.
**OFF by default** (`enabled: false`) because extraction costs one small
LLM call per user turn; flip `enabled: true` in threads.yaml to turn her
into the person who asks "how did the interview go?".

## Feature 19 - Interruption manners (config/interruption.yaml)
Barge-in by voice already existed. New:
- a RECOVERY line: when you cut her off while she was really mid-reply,
  she hands you the floor ("Hm? Go ahead, I'm listening."). Gated:
  min reply length, min gap (20 s), max 2 in a row (then a silent stop
  until ~10 min pass), so interrupts never become a "yes?" loop.
- keyboard SHUSH: ctrl+alt+x stops her voice mid-sentence (no turn
  launched, purely stopping audio). Configurable/disablable via `hotkey`.
- typing cuts in: sending a message while a turn is still running trips
  her interrupt monitor and waits up to 4 s for the turn to end,
  replacing the old "(still finishing the last turn)" bounce.

All four are independent toggles; tests: tests/test_circadian.py,
tests/test_agenda.py, tests/test_threads.py, tests/test_interrupt.py.

# Features 20: simple web search (config/websearch.yaml)

A real person does not know last night's score or today's weather -
she looks it up.

**Off by default** (`enabled: false`): enabling costs one tiny LLM
classification call per user turn, so you opt in deliberately.

## How it works

* On each user turn she quietly asks the model: "would the web help
  right now (news, weather, prices, current events)?" - reply is strict
  JSON `{"search": false}` or `{"search": true, "query": "..."}`.
* If yes: ONE DuckDuckGo query via the `ddgs` package (no API key) and
  the top ~5 snippets land in her SYSTEM context for that reply only.
* The same query inside `cache_hours` (3 h) is answered from the small
  on-disk cache `config/websearch_cache.json` - no re-hit of the
  provider. Failures are never cached; a failed lookup degrades to
  "couldn't look it up" guidance, never a broken turn.
* Search-triggered turns take ~2-4 s longer; all other turns are
  untouched. Only the chosen search words leave your machine - never
  your chat.

## Keys (`config/websearch.yaml`)

| key | meaning |
|---|---|
| `enabled` | turn the feature on/off (default off) |
| `max_results` | snippets injected (default 5) |
| `timeout_s` | per-search timeout in seconds (default 8) |
| `cache_hours` | TTL of the per-query cache (default 3) |
| `max_entries` | rows kept in the cache file (default 200) |

The engine is pure and testable (core/websearch.py; the ddgs import is
lazy so importing the app or running the suite needs neither the
package nor any network). Tests: tests/test_websearch.py.

All toggles are independent; to use it: flip `enabled: true` in
config/websearch.yaml and restart.

# Features 21+22: patient turn-taking + her listening noises
(config/listening.yaml)

A person doesn't answer the second you stop for breath, and doesn't
sit mute while you rattle on, either.

**Off by default** (`enabled: false`) - this changes her listening
manner; the old fixed capture (stop on 2.0 s of silence) is exactly
what runs while this is off.

## Feature 21 - patient turn-taking (endpointing)

* Every ~0.6 s of pause, a cheap partial Whisper call reads what you
  have said SO FAR (last `tail_window_s` seconds).
  - A tail that promises a continuation ("...and then we went to
    the", a hanging comma/dash, or `open_words`) buys her
    `max_grace_s` of extra patience (default 3.0 s) on top of
    `end_silence_s` (1.6 s).
  - A complete phrase (a closing mark, or a last word that isn't
    open-ended) ends the turn once `end_silence_s` is held.
  - Barely anything heard yet -> `min_words_grace_s` extra patience
    (you said one word, maybe about to continue).
* Config knobs: `end_silence_s` (1.6), `max_grace_s` (3.0),
  `min_words` (2), `open_words` (editable list).
* Safety nets: the outer `max_seconds` and an extreme-silence stop
  (`end_silence_s + max_grace_s + 2 s`) can never hang.

## Feature 22 - listening noises (backchannels)

* Mid-monologue, in the silence window (`backchannel_from_s` 0.9 s to
  `backchannel_to_s` 1.4 s), after `backchannel_min_speech_s` (6 s)
  of you talking and no more often than `backchannel_gap_s` (9 s),
  she plays one tiny line ("Mhm.", "Right, right...", "No way.").
  You keep the floor - these are non-turn-taking.
* The recorder drops the echoed mic tail (`mute_s`, 0.7 s) right
  after her clip so her voice never pollutes your transcript.
* The line bank lives in the same YAML; EMPTY it and the noises stop.

Both run inside the standard capture (core/recording.py gained the
OPTIONAL `pause_judge` hook and a configurable preroll; with no judge
the recorder is byte-identical to before). The engine is pure:
core/turn_taking.py (policy only, explicit inputs). Tests:
tests/test_turn_taking.py (+ the re-routed capture patch in
tests/test_text_input.py).

To use: flip `enabled: true` in config/listening.yaml and restart.
Tune patience live with `/reload`-less config restarts, then tune
`backchannel_gap_s` to taste.

# Feature 23: her ears - Whisper large-v3-turbo
(src/core/config.py -> resolve_whisper_settings)

Her auto-pick on an NVIDIA GPU was large-v3; it is now **large-v3-turbo**:
the same encoder, 4 decoder layers instead of 32 - several times faster
transcription at about half the VRAM (~1.6 GB float16 vs ~3.1 GB), which
matters next to Live2D on a 4 GB card. English accuracy is within noise
of large-v3. The no-GPU fallback (small / cpu / int8) is unchanged.

* The turbo weights download ONCE from Hugging Face on first launch
  (~1.6 GB), then run fully local and offline from the HF cache.
* Also new: personality.json may pin the ears explicitly - add
  `"whisper_model": "large-v3"` (and optionally `whisper_device`,
  `whisper_compute_type`) at top level and restart to roll back or
  experiment. Any error there logs and keeps the old behavior.
* Bonus: Feature 21's mid-pause partial checks decode visibly faster.

Tests: tests/test_whisper_turbo.py (6).

# Bug fix (Feature 23b): one stalled TTS call can no longer mute her
(src/core/audio.py Speaker._synth_guarded; src/she.py; config tts_synth_timeout_s)

On 2026-10-31 03:14 the Fish Audio API returned HTTP headers for one
sentence and then stalled mid-stream. Her ONLY synthesis thread sat
blocked inside that read for the provider's whole 240-second read
timeout - every reply queued behind it went silent while STT worked
fine. New behaviour:

* Every synth attempt runs on a throwaway daemon thread with a hard
  wall-clock cap (`tts_synth_timeout_s`, default 30 s) and is retried
  once; a still-stuck sentence is dropped and the queue moves on.
  Normal syntheses (~1-3 s) behave exactly as before.
* The Fish HTTP client itself is built with the same cap, so stuck
  body reads die at 30 s instead of 240 s.
* Tunable via personality.json (`tts_synth_timeout_s`, floor 10 s); a
  /reload applies it live (watchdog field + client rebuild).

Tests: tests/test_tts_timeout.py (9).

# Feature 24: long mode - she unpacks when you actually ask
(config/verbosity.yaml; src/core/verbosity.py; wiring in she.py + app.py)

Her persona keeps replies short (two-to-four spoken sentences) on purpose
- that is what a voice companion should sound like. When you really want
the full story, you can now ASK for it:

* `/long` in the text box (or console) = sticky long mode for the
  session; `/short` puts it back. Before each turn the right override
  paragraph is appended LAST so it beats the persona's length rules.
* Phrase triggers stretch a SINGLE turn only (never sticky): "tell me
  everything", "go on", "keep going", "don't stop", "the long
  story", "unpack it", "walk me through it" - word-boundary,
  configurable in the YAML.
* The override also cancels her end-on-stacked-questions habit (at
  most one short question, or a statement to land).
* Not a conversation turn: the toggle says one confirm line and takes
  no history/memory/LLM call. Feedback/commands are feature-owned
  lines in the YAML; personality.json stays untouched.
* Drawbacks worth knowing: spoken long turns are minutes of listening
  (~150 wpm) and chain many TTS synth calls (per-sentence failure
  risk is one sentence thanks to Feature 23b) - so the mode is
  ask-scoped by design, not always-on.
* OFF by default (`enabled: false`): while off, /long is an unknown
  command and the phrases are just words.

Tests: tests/test_verbosity.py (16).

# Feature 25: post-flow grace - she keeps listening after deciding
(recording.py post_grace_s; config/listening.yaml; tests/test_post_grace.py)

The complaint this fixes: she could STILL cut you off the moment she
decided you were done (silence threshold met, or the Feature-21 judge
saying 'done') - and anything you added right after was lost.

* Once she decides you're done, she keeps listening `post_grace_s`
  extra seconds (yaml ships 3.0).  Speak again INSIDE the window and
  she folds it into the SAME recording - the cutoff is reversed and
  the whole listen/think loop continues (Feature 21 keeps judging the
  next pause).  Stay quiet and the stop fires just that many seconds
  later.
* Costs latency when you DO finish: every turn's reply now starts up
  to `post_grace_s` later.  Lower it / set 0 (old behavior) to taste.
* Needs the master `enabled: true` in config/listening.yaml.

# Bug fix (found while building this): silent config-file fallbacks
Seven core modules resolved their config dir ONE level short
(src/core -> src instead of the project root), so their YAML never
loaded and every runtime config sat on code defaults without any
error: turn_taking (Features 21+22 - your listening.yaml flip would
have been IGNORED), verbosity (Feature 24), websearch (Feature 20),
plus circadian/agenda/threads/interruption (Features 16-18).  Now all
use the standard three-levels-up path like config.py.  A canary
phrase in config/verbosity.yaml locks the regression (its absence
from the loaded config fails a test).

# Feature 26a: brain swap by .env + conversation temperature fix
(core/config.py GEMINI_MODEL override; config/personality.json temperature 1.5 -> 1.0; tests/test_model_choice.py)

The A/B that mattered: the cloud provider rotated its lineup to only two minds
- gpt-oss-120b (the old default) and qwen-3.8-27b.  Same persona, same
prompts, same temperature, side by side: gpt-oss performed a REsume of
Eve ('a carousel of viewings, a couple of high-stakes negotiations')
while qwen answered like a PERSON ('Did you check for whiplash? ... I
sold nothing today ... you look like you need someone to be a little
useless for once.').  Aliveness lives in the model, so:

* The live `.env` model is qwen-3.8-27b (her brain at the time).
* Flip that one line to gpt-oss-120b + restart to compare ears-on.
* Temperature dropped from 1.5 to 1.0: 1.5 was cooking the 120B into
  wobble; 1.0 is the sweet spot for both.
* Watching for: qwen is smaller (27B) - in long sessions check she
  still remembers established facts and keeps the body-tag format out
  of spoken text.  If she drifts or narrates aloud in brackets, fall
  back to the old line and say so.

# Feature 12b: SFX clips in HER OWN voice (tools/gen_sfx.py)
assets/sfx shipped empty - no stock pack matches her Fish voice.  The
new tool synthesises 2 clips per stem with the SAME client/voice/model
the app speaks with, decodes, trims leading/trailing silence,
peak-normalises and writes assets/sfx/<stem>_<n>.wav.  A 50 s 'gasp'
hallucination from the free tier is why MAX_CLIP_S=4.0 discards
anything longer.  Run:
    .venv\Scripts\python.exe tools\gen_sfx.py [--dry-run|--force|--only X]
Restart once after generating (the clip folder is scanned at startup).
14 clips shipped: heart/tender/giggle/breath/kiss/suck/gasp x2.

# Config/test reconciliation (user enabled features at runtime)
listening.yaml, verbosity.yaml, emotions.yaml and body_actions.json now
carry the user's enabled:true choices - kept as-is.  Stale tests that
asserted 'shipped off' were reworked to validate STRUCTURE instead of
state: emotions (mood -> registered expression, all moods present),
verbosity (types + yaml canary), hand gestures (listing agrees with the
enabled flag), SFX no-op tests (hermetic empty folder).  Code fallback
DEFAULTS in turn_taking.py/verbosity.py are back to False so a missing
yaml never forces features on; the yaml files stay enabled.
One real config bug fixed: emotions.yaml mapped idle/relaxed to the
'relaxed' expression, which is not registered (no such .exp3.json) -
both are null now (no expression), matching the built-in defaults.

# Feature 12c: words become real sounds at the exact spot (splice)
The old path spoke "mwah" AND fired kiss_1.wav (also her voice saying
"mwah") at the sentence start - a double-spoken word, misplaced.  Now
config/sfx.yaml `splice: true` splits every sentence at its triggers
(core/sound_splice.py): the spoken fragments synth individually and a
cue part (no audio) plays between them, so the word itself is never read
aloud and the sound lands exactly where it was.  A 0.25 s beat
(cue_beat_s) lets the cue land before the next words.  The bubble still
shows the word - only TTS loses it.  Missing clip = the word stays
spoken (nothing silently vanishes); splice: false restores the old
behaviour.  Foley: TTS can only articulate, so tools/gen_sfx_foley.py
synthesises kiss/breath/suck/gasp with numpy (deterministic, offline,
royalty-free) and overwrites those 8 voice files; heart/tender/giggle
stay her voice because they ARE vocalisations.  Run:
    .venv\Scripts\python.exe tools\gen_sfx_foley.py [--dry-run|--force|--only X]
Tests: test_sound_splice.py (splitter/config), test_sfx_foley.py
(durations/levels/determinism/naming); wiring tripwires updated.
Gate 737 passed / 1 known proactive failure.

# Feature 12d: the rest of the sound-script vocabulary
Seven new cues, mapped to the sounds the prompt already asks her to write.
Her voice (tools/gen_sfx.py): moan (mmm/mmh/mmph), whimper (hnnng/nngh/
nnh), sigh (sigh/haaah/aahh), laugh (hehehe/haha/teehee) and purr
(prrr/mrrr/mrrp).  Procedural foley (tools/gen_sfx_foley.py): heartbeat
(ba-dum/thump-thump), sniff (sniff/snff) and gulp (gulp/glp).  Foley now
ships 3 takes per stem; the voice stems gained a third take where Fish
cooperated (tender_3/giggle_3 needed one retry - the two 47.6 s
hallucinations were discarded by MAX_CLIP_S as designed).  41 wavs
total; every mapped stem resolves.
Ownership fix: gen_sfx.py no longer lists kiss/suck/gasp (already foley
since 12c) or breath - a new tripwire test
(test_voice_and_foley_stems_never_overlap) proved breath existed in BOTH
generators, so a --force run of the voice tool could have overwritten its
foley with a spoken word.  Voice tool = vocalisations only; foley tool =
noise transients.
config/sound_scripts.json gained a playful line (hehe, haha, teehee,
prrr, mrrp, ba-dum, thump-thump, sniff, gulp) so the model actually
emits the new tokens.  Tests: expanded detection + no-false-positive +
yaml/defaults sync, splice coverage for all 8 new words, foley
durations/levels/3 variants.  Gate 742 passed / 1 known proactive
failure.

# Test hygiene: proactive config test follows the user's tuning
test_config_loads_proactive_fields used to pin 30/3/false from an older
personality.json, so the user's tuned 20/20/true turned it into a
permanent failure.  It now reads config/personality.json and asserts the
loader agrees with the file, plus structural invariants (positive
interval, 1+ daily cap, 0-23 quiet hours, pools present, idle excluded
from moods).  Numeric/bool knobs stay user-owned; persona text is
untouched.  Gate: 743 passed / 0 failed.

# Fix: model flicker on hover / when the speech bubble appeared
Revealing the speech panel used to resize the translucent pet window,
move it, and only then reposition the OpenGL face - so the model sat a
panel-width away from its parked spot for one frame (the flicker) on
every hover or new sentence.  The side column's width is now reserved
permanently: the window never resizes or moves on reveal.  The panel
just appears inside the reserved column, and a window MASK expands over
it.  While the panel is hidden the mask is the old compact frame, so
the empty column neither paints nor swallows desktop clicks/hover.
Parked position still stores the compact frame (restore shifts the real
window left by the reserved width), so a restart puts her back on the
same spot.  Tests: test_reveal_never_resizes_or_moves_the_window pins
the window geometry and the mask; test_parked_position_roundtrips_with_
the_reserved_column pins the save/restore offset.  Gate: 745 passed.
# Canon: Evelyn, Marin-era memories retired
2026-10-31. Evelyn is the canon character. The two old `summaries.json`
entries that injected Marin ("cosplay enthusiast and part-time model",
"no internet access") into every turn are archived to
`config/archive/marin_summaries.json` and the live file is now empty.
Pre-Evelyn episode logs moved to `config/archive/episodes/`. The vector
collection was renamed `marin_memories` -> `evelyn_memories` so old
semantic memories are never queried again (the old collection stays on
disk untouched). `config/memory.json` was rebuilt from ~45 facts to 11
durable third-person user facts (music, Visual Kei, lives in Guwahati,
lives alone, games, draws, the Moon Morning set); everything ephemeral
("I have chicken", "It's almost 2 a.m.") or meta ("search the internet
before answering") is archived.

# Feature 27: aliveness layer + realtor life + honest memory intake
Fixes the flatness bugs found in the personality audit without touching
persona text:

**New `config/aliveness.yaml` (feature-owned, `refresh /reload`-safe):**
- `turn_shape` — end on statements, never two consecutive
  questions, max one question per reply. The interview cadence
  (52% of replies ended in "?") traced to the persona's "End on a
  hook: a question" — this block is appended after the persona and
  overrides it without editing the card.
- `listening` — pick up one specific thing the user said; no
  therapist boilerplate ("that sounds hard").
- `in_character_fallback` — never mention being offline, access,
  tools, options lists, or "anything else?"; anti-assistant leak.
- `opinions` + `example exchanges` — fewer generic reactions.
- `closeness_tiers_extra` (150, 200) — at score 200 she now gets the
  settled-hint instead of the honeymoon/sexual tier; the fixed
  persona tiers always win if the user defines the same score.
- `proactive_instruction` — the proactive path now generates with her
  FULL system prompt (persona + memory + agenda + circadian + last
  exchange) and this instruction. The generic "You are {name}, a
  companion..." card is gone. A due dangling thread is asked BEFORE
  generating. Mood tags from generated lines are parsed, applied to
  the face and stripped before TTS/bubble.
- `daily_summary` — on shutdown, the current session is summarized
  even when it never hit the old 40-message trigger, so "Recent
  conversation history" is Evelyn's from yesterday, not frozen
  Marin text from Oct 10.
- `question_guard` — a hard one-turn append: if the previous assistant
  reply ended with a question, the next one gets an explicit
  "this one must not" line at the very end of the system prompt.

**RealTOR life:** `config/agenda.yaml` + `core/agenda.py` defaults
rewritten from the leftover writer schedule (chapter draft, editing
deadline) to Evelyn's real one: 5:40 espresso/skincare, 8:00 calls and
early showings, 10:30 listing work, showings/paperwork until six, wine
and no phone at 20:00; weekends are farmers market and a gallery
opening she leaves after twenty minutes. `config/circadian.yaml`
wording: tea -> espresso, flat -> apartment.

**Honest memory intake:** new pure `core/memory_hygiene.py`
(`clean_fact` / `is_durable_fact` / `parse_facts`). `_extract_facts`
now asks for third-person JSON and stores only durable user facts —
ephemeral state, meta/tool instructions, assistant lines, questions
and vague fragments are dropped at the filter, not after they landed
in memory. `/reload` now also pushes merged closeness tiers into the
live RelationshipTracker.

`config/personality.json` was NOT modified.  Tests: +31
(`test_aliveness.py`, `test_memory_hygiene.py`, agenda canon guard,
agenda label updates).  Gate: 776 passed / 0 failed.
# Feature 27b: same-day restart continuity
2026-10-31. The rolling conversation window lives in RAM, so every
run.bat launch started with amnesia even though today's transcript was
already on disk: restart at 3pm and breakfast-she didn't exist anymore.
On init, VoiceCompanion now replays the recent tail of TODAY'S episode
log into history (config/aliveness.yaml 'restart_history', shipped as
40) and seeds last_exchange from the log's closing pair, so the first
turn after a restart opens with continuity and 'Last exchange' filled.
The replay is capped at the same ceiling _trim_history enforces
(max(max_history, summarize_after * 2)), so a restored window can never
trip the in-session summariser on turn one. Midnight is a natural
cutoff (yesterday is not replayed). Pure helpers select_replay /
last_exchange_pair live in core/aliveness.py; the pool knob is
feature-owned, personality.json untouched. Tests: +13
(test_restart_continuity.py - selection, loader, real episode-store
path, launch wiring, ceiling). Gate: 789 passed / 0 failed.

# Feature 30: cadence measurement tool (Tier 1 #3)
tools/measure_cadence.py reads config/episodes/<date>.json and prints
per-day cadence stats: assistant messages, % ending with a question,
% containing one, avg length, plus all-day weighted totals
(--json for machine output).  This is the before/after ruler for the
aliveness layer: baseline Oct 31 = 54.1% end-in-question on 133
messages (before the layer shipped); Oct 30 = 32.4%.  Run it after a
session with the new build to see whether the turn-shape block moved
her off the interview cadence.  Pure analyze()/load_days() are tested:
tests/test_measure_cadence.py +5.  Gate: 794 passed.

# Feature 28: silent narration (Tier 1 #2)
She can act, not only talk: prompt block (feature-owned, in
config/aliveness.yaml) teaches one short **stage beat** per reply;
core/narration.py is a pure splitter; every speaking path (body-control
_speak, legacy and CLI sentence splits, proactive) now queues only the
voice words and diverts narration spans to the bubble display instead.
Stray asterisks can never be voiced - stripping is unconditional and
defensive.  Narration stays in history/episodes (it teaches the format
and keeps continuity); body tags attached to narration-only frames are
dropped (tag-free beats are what the prompt teaches).  +14 tests (pure
splitter + tripwires)

# Feature 29: self-written memory (Tier 1 #4)
She decides what to remember: at the end of a turn she may write one
private {{remember: ...}} note (curly braces so the body/mood tag
parser leaves it alone).  It is never spoken and never shown in the
bubble; after the turn completes it is harvested through the same
durable-fact hygiene as auto-extraction (clean/durable/dedupe), gated
by config/aliveness.yaml self_notes (true) with max_notes_per_day 5,
and stored to memory.json + the vector store by VoiceCompanion.
_harvest_memory_notes runs BEFORE passive extraction so equivalents never
duplicate.  CLI and GUI turn paths share the harvest.  +15 tests incl.
a functional harvest through the real Companion class object and the
gate/cap behavior.  Tests total +34; gate: 823 passed / 0 failed.

# Phase 1 close-out: startup hygiene, voice-failure UX, backup + doctor
2026-11-15.  The remaining Phase 1 polish landed together; all changes
are feature-owned and the persona file was not touched.

- Logs: `core.config.setup_logging` now writes INFO by default instead
  of DEBUG, with 5 MB x 3 rotation (the old 10 MB x 5 was mostly HTTP
  noise).  `EVELYN_LOG_LEVEL=DEBUG` restores verbose logging;
  `EVELYN_LOG_MAX_MB` and `EVELYN_LOG_BACKUPS` override the bounds.
  Noisy client libraries go to WARNING in normal mode.
- Stop sequences: `core.model.cap_stop_sequences` trims/dedupes to the
  provider cap once and no longer warns every launch.
- Whisper: `core.whisper_cache.load_cached` tries `local_files_only=True`
  first, so warm starts skip the HuggingFace revision check; a true
  cache miss falls back to the normal download.  Startup logs whether
  the model came from cache or download.
- Voice failures: after the existing 30 s cap + one retry, Speaker
  invokes `on_tts_failure`; the app emits `Bus.voice_issue` and the pet
  appends a one-time "(Voice unavailable - the reply is in the bubble.)"
  note.  The text bubble stays visible, the note is display-only (never
  spoken), and the bubble/model layout is unchanged.  Notices are
  rate-limited to 20 s.
- Backups: `tools/backup_data.py` zips `config/memory.json`,
  relationship/runtime state, `config/episodes/`, `config/archive/`, and
  `memory_store/`.  Restore refuses to overwrite unless `--force`, and a
  forced restore writes a `pre-restore-...zip` first; archive members
  are checked for traversal and symlinks.
- Memory doctor: `tools/memory_doctor.py` compares facts and current
  summaries with vector IDs/documents (read-only), reports missing,
  stale, and changed items, and exits 1 on drift.  Live check:
  15 facts + 3 summaries = 18 vectors, all matching.
- Cadence ruler: `tools/measure_cadence.py` now strips silent
  `**narration**` and `{{remember: ...}}` notes before counting
  questions, and reports beats/notes.  After-layer sample (Nov 5-8,
  n=17): 1 end-question (5.9%), 3 contain-question (17.6%), 5 narration
  messages, 2 one-word labels, 0 self-notes.
- Prompt quality: only the feature-owned narration block changed - it
  now forbids bare body labels (`**tilt**`, `**wink**`) and asks for a
  full subject+action beat (`**she tilts her head**`).  Self-notes were
  not tuned; the sample had no durable user reveal worth a note.
- Episodes: 2026-10-09 through 2026-10-18 were moved (bytes verified,
  never deleted) from `config/episodes/` to
  `config/archive/episodes/`; Oct 30 onward stays active.

Tests: +35 (`test_startup_polish`, TTS UX, cadence narration/notes,
backup/restore, memory doctor).  Gate: 875 passed / 0 failed.


