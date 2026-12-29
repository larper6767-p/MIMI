# Architecture

Evelyn is a single-process Python application with two entry points:

- `src/app.py` - desktop pet GUI (PySide6).
- `src/she.py` - terminal companion; also owns the shared `VoiceCompanion`
  turn pipeline used by the GUI.

Both entry points build the same core services: `Config`, `ModelInterface`,
`Speaker`, `MemoryManager`, and the optional vector store. The GUI adds the Qt
window, signal bus, timers, and the VRM/sprite renderer.

---

## Runtime map

```text
                    +-------------------+
  microphone ------>| core.recording    |----> Whisper (cache-first)
                    | VAD / endpointing |      core.whisper_cache
                    +---------+---------+
                              |
                              v
  keyboard / GUI ----> VoiceCompanion (src/she.py)
                              |
                 +------------+-------------+
                 |                          |
                 v                          v
        memory + episodes            web search / agenda
        core.memory / memory.*       core.websearch / core.agenda
                 |                          |
                 +------------+-------------+
                              |
                              v
                     ModelInterface (Gemini / Ollama)
                              |
                    streaming sentence parser
                     (body tags / mood tags)
                              |
              +---------------+---------------+
              |                               |
              v                               v
        Speaker (Fish Audio)             GUI Bus -> Pet
        cache / ducking / retries        bubble, mood, body tags
              |                               |
              +---------------+---------------+
                              |
                              v
                    episode log + daily summary
```

The CLI follows the same path but prints text instead of emitting Qt signals.

---

## Entry points and GUI split

### `src/app.py`

Owns process startup:

1. Redirects `stdout`/`stderr` when running under `pythonw`.
2. Installs `sys.excepthook` / `threading.excepthook` crash handlers.
3. Parses CLI arguments (`--config-dir`, `--hotkey`, `--art`, `--size`).
4. Loads `config/avatar.json` (template: `avatar.example.json`; renderer is
   `vrm` or `sprite`), `vision.yaml`, and `text_input.yaml`.
5. Builds the requested VRM renderer; a missing model, unavailable runtime, or
   initialisation failure falls back cleanly to sprites (no Live2D path).
6. Builds the `PetCompanion` controller and the `Pet` widget.
7. Wires the Qt signal bus, tray menu, global hotkeys, timers, and wake word.
8. Provides small compatibility re-exports (`Bus`, `FaceLabel`, `Pet`, etc.) for
   callers and tests that import from `app`.

### `src/gui/`

The Qt-only building blocks live here so `app.py` is not the only home for
reusable window code:

| Module | Responsibility |
|---|---|
| `gui/art.py` | Art-directory resolution, mood sprites, placeholder rendering |
| `gui/bus.py` | Qt signal contract between controller and window |
| `gui/widgets.py` | `FaceLabel`, `TypingIndicator`, `StatusIndicator`, `TouchZoneOverlay`, `BubbleTail` |
| `gui/runtime.py` | `ProactiveTimer`, `WakeWordThread` |
| `gui/panel_window.py` | Normal Qt window hosting the generated control panel and owning its local server |
| `gui/panel_server.py` | `127.0.0.1` static/API server with a per-session token and origin checks |
| `gui/panel_bridge.py` | Qt-free apply/reset/undo/action/status bridge for every panel setting |

`app.py` re-exports the public names (`Bus`, `FaceLabel`, `TypingIndicator`,
`StatusIndicator`, `TouchZoneOverlay`, `BubbleTail`, `ProactiveTimer`,
`WakeWordThread`) so imports remain stable.

### `src/she.py`

`VoiceCompanion` is the shared conversation controller. It owns the model loop,
speech queue, memory harvesting, summaries, commands, and shutdown behavior.
The GUI subclass `PetCompanion` overrides delivery points to emit bus signals
and to drive the avatar renderer through the semantic intent protocol.

---

## Core modules

| Area | Modules | Notes |
|---|---|---|
| Configuration | `core/config.py` | Validation, hot reload, logging policy, persona + runtime state |
| Settings panel | `core/settings.py`, `core/atomic.py` | Schema validation, storage resolution, atomic config/.env writers, secret masking |
| LLM | `core/model.py`, `vision/attach.py` | Gemini/Ollama streaming, turn fallback, stop-sequence limits, vision attachment |
| Speech input | `core/recording.py`, `core/turn_taking.py`, `core/whisper_cache.py` | VAD, endpointing, interrupt monitor, cached Whisper load |
| Speech output | `core/audio.py` | Fish Audio `s3-pro-free` synthesis, timeout guard, retry, model-keyed cache, ducking, failure callback |
| Voice direction | `emotion/voice_direction.py`, `config/voice_direction.json` | Sentinel prompt block, `{{fish:...}}` -> `[tag]` TTS conversion, display/history stripping, max-three-per-sentence cap |
| Conversation memory | `core/memory.py`, `core/memory_hygiene.py`, `core/memory_notes.py` | Facts, summaries, durable filtering, self-note harvesting |
| Vector memory | `memory/vector_store.py` | ChromaDB adapter, stable IDs, startup sync |
| Prompt layer | `core/aliveness.py`, `core/verbosity.py`, `core/circadian.py`, `core/agenda.py`, `core/threads.py`, `core/interruption.py`, `core/prompt_budget.py` | Feature-owned prompt text, contextual lines, and prompt-size accounting |
| Senses | `core/websearch.py`, `vision/screen_capture.py` | Optional web lookup, on-demand in-memory screenshot |
| Emotion | `emotion/__init__.py`, `emotion/mood_delivery.py`, `emotion/sound_script.py`, `emotion/style_detector.py` | Mood delivery and sound scripts |
| Avatar layer | `avatar/renderer.py`, `avatar/intents.py`, `avatar/vrm_map.py`, `avatar/vrm_moods.py`, `avatar/vrm_models.py`, `avatar/vrm_animations.py`, `avatar/factory.py`, `avatar/config.py`, `avatar/vrm_protocol.py`, `avatar/vrm_widget.py`, `avatar/vrm_renderer.py` | Renderer protocol, semantic intents, VRM translation, Evelyn mood map, validated user-model profiles, VRMA clip manifest, factory, nested config, VRM web protocol, Qt host and renderer |
| Body / animation | `behavior_state.py`, `behavior_director.py`, `lipsync.py`, `core/framing.py` | Pure state model, motion budget, semantic director, framing |
| Touch | `core/touch.py`, `touch_reactions.py` | Zone classification, escalation, spoken reactions |

---

## Avatar layer (`src/avatar/`)

The avatar layer is the boundary between the conversation/behaviour code and
the concrete renderer. Its pure-Python modules (`renderer`, `intents`,
`vrm_map`, `factory`, `config`, and `vrm_protocol`) do not import Qt or a web
runtime. `vrm_widget` and `vrm_renderer` are the Qt/Web adapters; only GUI code
imports them. The factory performs renderer-specific imports only when a VRM
model is requested and exists. Sprite is the only fallback; Live2D is removed.

| Module | Responsibility |
|---|---|
| `avatar/renderer.py` | `AvatarRenderer` protocol (rendering, interaction, speech, body actions, motion) and the simplified `Capabilities` dataclass |
| `avatar/intents.py` | Semantic intent vocabulary, units, ranges, and anatomical signs (no native parameter or `raw.*` namespace) |
| `avatar/vrm_map.py` | Loads `config/avatar_maps/vrm.json` and translates intents to normalized-bone offsets, lookAt yaw/pitch, expression weights, and the auto-blink flag |
| `avatar/vrm_moods.py` | Loads `config/vrm_moods.json` (Evelyn's mood vocabulary -> VRM presets plus non-eye intents), filters moods by loaded expressions, composes `clamp(mood + intent, 0, 1)`, and eases mood layers with `1 - exp(-k*dt)` crossfade |
| `avatar/vrm_models.py` | Trust boundary for user models: GLB magic/container and VRM extension validation, 200 MB limit, SHA-1 library import, calibration/licence profile JSON, recent-model state, and licence formatting.  Standard library only |
| `avatar/vrm_animations.py` | Loads `assets/animations/manifest.json`, rejects non-redistributable licences, missing/escaping files, and duplicate clip names, and maps gesture/touch tags to clips.  Standard library only |
| `avatar/factory.py` | Selects the renderer from `renderer`; `vrm` builds `VrmRenderer`, unknown/legacy values fall back to sprites (`None`), and a missing model/runtime/initialisation failure returns `None` (sprite fallback) |
| `avatar/config.py` | Loads the nested avatar config (`vrm`/`sprite` only), drops removed stale sections, ignores legacy `live2d.json`, and writes the nested shape |
| `avatar/vrm_protocol.py` | Pure-Python JSON command/event schema for the VRM web renderer, with strict field validation for semantic intents and mapped poses |
| `avatar/vrm_widget.py` | Transparent `QWebEngineView` plus `QWebChannel` bridge for `web/vrm`; emits ready/loaded/error/hit/frame_info/model_bounds signals |
| `avatar/vrm_renderer.py` | `AvatarRenderer` implementation over `VrmWidget`; loads the model, applies the `vrm.json` rest pose, runs the animated intent loop, maps intents, exposes `widget` for Qt geometry, and provides capabilities plus safe no-ops for unsupported motion methods |

### Intent layer

The brain and behaviour director speak semantic intent names such as
`head.yaw`, `eyes.y`, `eye.left.open`, `mouth.smile`, and `breath`. The intent
module owns their units and inclusive ranges; the VRM map owns normalized bone
names, signs, and clamping. Left/right stays anatomical so the caller does not
change when the renderer maps it.

Unknown intents are dropped by the map, and intent values are clamped to the
documented range before translation. There is no `raw.<Param>` escape hatch;
the director may emit only `DIRECTOR_INTENTS`.

### Capabilities and action filtering

`Capabilities` reports what the loaded renderer/model can actually do: moods,
registered expressions, mapped semantic intents, gestures, look-at support,
and renderer-specific metadata. It no longer carries Live2D-era raw parameter,
fx, or motion-file fields.

`VrmRenderer.capabilities()` is built from the page's `loaded` payload by the
pure `capabilities_from_loaded()` helper. The payload reports the VRM version,
humanoid bones, expression names (presets plus custom names such as
`Fcl_ALL_Blush`), lookAt support, spring-bone count, model height, materials,
and the VRM licence block (author, commercial usage, redistribution,
modification, credit notation, and violent/sexual flags). The renderer logs
that licence block on load and keeps it in `caps.meta["license"]`. The app
refreshes capabilities from the live renderer each turn, because the model
finishes loading after startup. A sprite fallback has no capabilities
(`caps=None`).

`build_body_prompt(ba, caps)` filters the BODY vocabulary through those
capabilities:

- moods must be present in `caps.moods`;
- disabled fx/look/gesture actions are omitted;
- fx/look/gesture actions must satisfy `action_available()`;
- `action_requires()` uses an explicit `requires` block when present, otherwise
  derives requirements from the action's semantic intents or expression;
- `requires.intents` and `requires.expression_any` are alternatives, so an fx
  action is available through a registered/mapped VRM expression such as
  `Fcl_ALL_Blush`;
- `extract_tags(..., caps=...)` is the parser backstop, so a tag the renderer
  cannot perform is dropped even if it reaches the parser.

Passing `caps=None` means no renderer capabilities are known (sprite fallback,
pre-load, or no model): `action_available()` is false for every action
(including requirement-free entries), `build_body_prompt()` returns an empty
string, and `extract_tags()` drops non-mood action tags. Mood tags remain
independent. There is no legacy prompt branch. The parser backstop is
deliberately not circular: it checks the action's declared requirements against
the renderer's reported semantic intents/expressions.

### Reloading body actions

`body_tags.reload_body_actions()` drops the cached `BodyActions` and reloads
`config/body_actions.json`. `PetCompanion.reload_body_actions(caps)` is the
app-facing entry point: it stores the current or new renderer capabilities,
rebuilds the BODY prompt, and the next per-reply `StreamingTagParser` uses the
new action table and capabilities. "Reload personality" calls it now; model
hot-swap calls the same function after loading a renderer.

### Physics and native-parameter rules

Live2D physics/parameter ownership rules and the drag-physics overlay were
removed with Live2D in Step 20. VRM owns its spring-bone physics in the web
runtime, and `VrmMap` only emits mapped normalized-bone, lookAt, and
expression intents. No `raw.*` parameter escape hatch remains, and the body
action config uses only semantic `intents` and `expression_any` requirements.

### Nested avatar config

`config/avatar.json` is the forward path and is user data, created on the first
write.  The committed template is `config/avatar.example.json`.  The shape is:

```json
{
  "version": 1,
  "renderer": "vrm",
  "model": null,
  "common": { "size": 400, "fps": 30, "body_control": true, "...": "..." },
  "vrm": {}
}
```

`avatar.config.load_avatar_config()` always returns this normalized shape and
accepts only `vrm` or `sprite`; `sprites`, unknown values, and legacy `live2d`
values map to `sprite`, and the stale top-level `live2d` section is dropped.
A flat legacy `config/live2d.json` is ignored, not read or rewritten;
`write_avatar_config()` always writes the nested shape. The running pet watches
`avatar.json`, tolerates it not existing yet, and adopts the first write.
Release staging excludes a user `avatar.json` and ships an example with
`renderer: "sprite"` by default (the model tree is excluded unless
`--with-model` is passed).

### VRM web renderer (Phase 2, Step 11)

The VRM path is a transparent Qt WebEngine page hosting a three.js scene:

- `web/vrm/index.html` defines a transparent canvas and an import map.
- `web/vrm/avatar.js` creates the camera, lights, `GLTFLoader` with
  `VRMLoaderPlugin`, loads a `.vrm` by URL, updates it with `vrm.update(dt)`,
  and reports capabilities.  Each loaded model captures its own normalized
  humanoid rest baseline; the configured `vrm.json` rest offsets are additive
  on top, and every pose/gesture/hand layer applies relative to that model's
  effective rest.  The effective rest is re-applied to **normalized** humanoid
  bones before every update, so `humanoid.update()` cannot overwrite the base
  pose.
- `src/avatar/vrm_widget.py` hosts that page in a `QWebEngineView` with
  `WA_TranslucentBackground`, a transparent page background, and a
  `QWebChannel` bridge.  It enables local-file access but not remote URLs, so
  the renderer stays offline.
- `src/avatar/vrm_protocol.py` owns the strict JSON contract between Python
  and JavaScript.  Commands are `load_model`, `hit_test`, `set_intents`,
  `set_mood`, `set_expression`, `play_gesture`, `play_clip`, `stop_clip`,
  `set_frame`, `set_fps`, `set_view`, `set_perf`, and `dispose`; events are
  `ready`, `loaded`, `error`, `hit`, `frame_info`, `model_bounds`,
  `load_progress`, `perf`, `clip_finished`, and `pose_notice`.
  `load_model` can carry the saved profile, the rest pose, and the source byte
  size (for progress); `hit` carries the mesh hit point, nearest bone, screen
  coordinates, and zone; `pose_notice` reports missing-bone skips visibly.
- `src/avatar/vrm_map.py` is the pure-Python intent -> VRM translator.  It
  reads `vrm.json`, clamps semantic values, and emits one absolute pose
  payload: normalized-bone X/Y/Z offsets in radians, lookAt yaw/pitch in
  degrees, expression weights, and the auto-blink permission flag.
- `src/avatar/vrm_renderer.py` implements `AvatarRenderer` over the widget.
  It loads the model when the page is ready, sends the `vrm.json` rest pose
  on the `loaded` event, maps `set_intents(additive, override)` through
  `VrmMap`, and exposes only capabilities whose real model targets exist.
  The `loaded` payload also carries VRM version, expression presets/custom
  names, lookAt, spring-bone count, height, materials, and licence meta;
  `capabilities_from_loaded()` normalises it and logs the licence fields.
  `Pet` uses the renderer's `widget` property for Qt geometry and mouse
  tracking; those calls are not part of the `AvatarRenderer` protocol.  The
  factory selects `vrm`, and returns `None` for sprites on any failure.
- After `loaded`, `VrmRenderer` starts a `QTimer` at the configured FPS.  Each
  tick composes one frame in this order: behavior director + blink, timed
  body-action/gesture offsets, lip sync, then eased cursor gaze.  The result
  is clamped by `VrmMap` and sent as exactly one `set_intents` command.  The
  director reuses `BehaviorDirector`/`BehaviorState`, blink reuses
  `BlinkController`, and lip sync reuses `LipSyncTracker`; nothing is
  duplicated in the VRM path. Cursor gaze uses the configured 12/10 degree
  head scales and half-scale eyes. When speaking without an envelope, the
  mouth falls back to the configured 75 ms random flap with attack/release alphas.
- `hit_test()` and touch zones use the page's asynchronous hit cache.  Hover
  probes are debounced ~120 ms after the cursor stops and use the cached
  projected bounds plus nearest projected humanoid bone; only a click/press
  asks for the full skinned-mesh raycast.  Probes stop during orbit, resize,
  and window drags.  Python keeps the last result near the cursor, and
  `hit_test()` never rejects from a result older than 250 ms or farther than
  the position tolerance.  Hit point -> nearest bone ->
  `head`/`face`/`shoulders` replaces the old projected bounding-box test.
- `config/avatar_maps/vrm.json` holds the measured intent map and the rest
  pose.  The upper arms use z -65/+65 degrees and the lower arms -8/+8.
  Step 12 signs are measured in `VRM_PHASE1_INVENTORY.md` section 12.
- `web/vrm/avatar.js` applies the mapped pose on top of the loaded model's
  effective rest pose every frame, before `vrm.update(dt)`.  Bone offsets are
  additive; lookAt and intent-owned expressions are absolute for that frame.
  Missing humanoid bones are skipped individually with a visible notice rather
  than aborting the pose.  Auto-blink is disabled only while `eye.*.open`
  intents are present.
- `VrmWidget` and its focus proxy/child widgets are transparent for mouse
  events. `Pet` therefore owns hover, drag, touch zones, and the resize margin
  over the model. The VRM renderer can also follow the global cursor itself
  (`common.cursor_follow`), so gaze works even when no mouse event reaches the
  widget.
- The orbit camera is described by the pure `avatar/view.py` `VrmView`
  (`yaw`, `pitch`, `zoom`, and Step 16c `pan_x`/`pan_y`/`pan_z`).  `set_view`
  updates it in the page; Alt/Ctrl-drag orbits, Shift-drag pans, the wheel
  zooms toward the cursor, and the tray View submenu offers full-body /
  upper-body / face / hands presets and a reset.  Default yaw/pitch/zoom/FOV
  live in `avatar.json` under `vrm.camera`, while the last user view, including
  pan, is saved in `pet_state.json`.
- Lighting lives in `avatar.json` under `vrm.lighting` and is represented by
  the pure `avatar.lighting.VrmLighting` state (clamping, color normalization,
  defaults). The key light follows VRoid Photo Booth's directional controls:
  horizontal angle (`-180..180`), vertical angle (`-90..90`), intensity
  (`0..2`), and hex color. Ambient, front-fill and rim intensities balance the
  rig so pale MToon materials keep their toon shading instead of clipping to
  white. The panel's **Lighting** tab writes these settings live through the
  `set_lighting` VRM command; `VrmRenderer` sends the full rig at startup,
  page-ready and after model swaps.
- `tools/vrm_preview.py` constructs `VrmRenderer`, so the standalone preview
  shows the same rest pose as the app.

three.js **0.186.0**, `@pixiv/three-vrm` **3.6.1**, and
`@pixiv/three-vrm-animation` **3.6.1** are vendored under `web/vendor/` with
their MIT licence files.  three-vrm-animation provides the VRMA loader plugin
and `createVRMAnimationClip`.  three-vrm 3.6.1 declares a peer
dependency of `three >=0.137` and is developed against three 0.186.0.  Exact
tarball metadata and SHA-256 hashes are recorded in `web/vendor/VERSIONS.md`.
No CDN is used.

The author-owned `characters/MIMI2.vrm` is a VRM 1.0 model (22.7 MB) included
in this open-source repository for free distribution.  It is stored with Git
LFS (`*.vrm filter=lfs diff=lfs merge=lfs -text`).  The model path passed to
the widget is converted to a `file://` URL for the page.

Step 14 mood mapping:

- `config/vrm_moods.json` maps all eleven Evelyn moods (`idle`, `joyful`,
  `excited`, `embarrassed`, `sad`, `angry`, `surprised`, `curious`, `relaxed`,
  `love`, `aroused`) to VRM preset weights and optional head/body/chest intents.
  It never invents a mood name and never uses a custom `Fcl_*` expression.
- Mood expression and intent layers crossfade independently with the
  configured `alpha = 1 - exp(-4.9*dt)` smoothing.  Each frame composes
  `final[name] = clamp(mood_weight[name] + intent_weight[name], 0, 1)`, so a
  mood is not overwritten by lip sync, blink, gestures, or cursor gaze.
- `Capabilities.moods` is Evelyn's filtered vocabulary, and the VRM BODY prompt
  lists those moods again.  Editing the mood file and calling
  `reload_emotions()` updates the weights and capabilities without a restart.

Step 15 user models and hot-swap:

- `avatar/vrm_models.py` validates a dropped/selected `.vrm` before any load:
  regular file, `.vrm` suffix, <= 200 MB, `glTF` magic + version 2, a readable
  JSON chunk, and a `VRM` or `VRMC_vrm` extension.  It reads metadata only and
  never executes or unpacks file content.  Rejections become a status bubble.
- Accepted files are copied to `characters/vrm/<sha1>.vrm`; that directory and
  its `<sha1>.profile.json` files are user state and gitignored.  The profile
  stores auto-calibration, licence metadata, and whether the licence was shown.
  Separately, `state/vrm_recent.json` stores the tray's recent paths.
- `web/vrm/avatar.js` calibrates framing from normalized `head`/`hips` world Y
  on first load and saves it through the renderer.  The saved `framing`,
  `head_y`, `hips_y`, and `zone_bones` are sent back on later loads.  The page
  raycasts on `hit_test`, maps the hit point to the nearest humanoid bone, and
  returns `head` / `face` / `shoulders`; eye bones count as head, lower torso
  bones as face, and shoulders/arms as shoulders.
- `Pet` owns drop events (`setAcceptDrops(True)`; the page and its child widgets
  reject drops), the tray's **Load model...** and **Recent models** actions,
  and hot-swap orchestration.  `VrmRenderer.swap_model()` keeps the old page
  model visible, clears every old-model cache (capabilities/actions/hits,
  active pose/gesture/clip, hand pose, expression overrides, notices and
  rest state), and loads the validated copy with its profile and rest pose.
  The page likewise clears all model-bound state and captures the new model's
  own rest baseline.  The `model_loaded_callback`
  then rebuilds capabilities and
  the BODY prompt via `PetCompanion.reload_body_actions(new_caps)`, resets the
  mood, writes the last model to `avatar.json`, updates recents, and shows the
  model/licence bubble.  No app restart is needed.
- The first successful load of a profile shows author, allowed uses,
  redistribution/modification, credit requirement, and violent/sexual flags.
  Later loads of the same profile do not repeat the licence bubble.

Step 15b VRM performance and stability:

- `EVELYN_VRM_PERF=1` (or tray **View > Show performance**) enables page
  counters: load phases (fetch/parse, rest pose + framing, shader compile,
  time-to-visible), per-frame `applyPoseFrame` / `vrm.update` / render ms,
  bounds-call and raycast counts, commands/s by type, long-task max, WebGL
  renderer string, device pixel ratio, canvas CSS/pixel size, and FPS.  The
  `perf` event is logged by `VrmRenderer`.
- World bounds are computed precisely once per load/rest-pose change and cached.
  Orbit and resize only re-project the cached eight corners; the 1 s heartbeat
  recompute was removed.
- `setSize` is debounced ~60 ms while the CSS-stretched canvas stays visible.
  `pixel_ratio` and `antialias` are optional `vrm` keys in `avatar.json`
  (default pixel ratio `min(devicePixelRatio, 1.5)`).
- Loading captures the new model's rest-pose baseline and applies the
  configured offsets to it **before** the model enters the scene, pre-compiles
  shaders while the old model is still visible, frames the camera from the
  posed bounds, then swaps and renders in one synchronous step.  Captured
  baselines and notices belong to the replaced model and are cleared on every
  swap; the configured offsets are re-applied to the new model's own rest.  Loader progress (using the source byte
  size when the file URL reports no content length) is forwarded to the status
  bubble.
- Large model imports (validate/SHA-1/copy) run on `QThreadPool`; small files
  used by tests stay synchronous.
- Orbit `set_view` commands are coalesced to one per animation frame, and
  `set_intents` is skipped when the composed frame is unchanged.

Step 16 VRMA animations:

- `web/vendor/three-vrm-animation` (3.6.1, MIT) registers
  `VRMAnimationLoaderPlugin` on the existing `GLTFLoader`.  `play_clip` loads
  a `.vrma` by URL, caches the model-independent `VRMAnimation`, builds an
  `AnimationClip` for the current model with `createVRMAnimationClip`, and
  crossfades it with `AnimationMixer`.
- `assets/animations/manifest.json` records name, file, source, author,
  licence, and tags for every committed clip.  `avatar/vrm_animations.py`
  accepts only a redistribution allow-list of SPDX licences and resolves each
  file inside the animation directory.  The six committed clips
  (`idle_a`, `idle_b`, `wave`, `nod`, `shake`, `tilt`) are original procedural
  pose keyframes authored by `tools/make_vrma_clips.py` under CC0-1.0.
- Per frame with a clip active the order is: rest pose base -> mixer clip ->
  director intent offsets (quaternion multiply) -> `vrm.update()`.  Intents are
  therefore additive on top of the clip, and stopping/finishing the clip fades
  back to the rest pose.  Bones missing from a dropped model are skipped by
  three-vrm and logged by `avatar.js`.
- Gesture tags that match a clip name or manifest tag play the clip; otherwise
  the existing procedural intent path runs. The old Live2D `scene1` hotkey and
  menu were removed with Live2D in Step 20.
- Mixamo FBX retargeting is not implemented: the vendored library only imports
  VRMA.  It remains a follow-up.

Step 16b idle clip scheduler:

- `VrmRenderer` picks a random manifest clip tagged `idle` every 12-30 s while
  the avatar is idle.  `vrm.idle_clips_enabled`, `vrm.idle_clip_min_s`, and
  `vrm.idle_clip_max_s` in `avatar.json` configure it.
- Eligibility requires a loaded model, idle enabled, liveliness > 0, no
  speech, no body action, and no other clip.  The last idle clip is excluded
  from the next choice.  Speech, touch, body actions, and disabling idle stop
  the active idle clip immediately.

Step 16c VRM view controls and head-yaw diagnosis:

- **Head-spin root cause:** the additive intent layer ran after the clip mixer.
  With a single action at weight < 1 the mixer blends toward its captured
  "original state", which could already contain the intent, so a fade squared
  (or cubed) the head turn.  `applyRestPoseBase()` now resets every rest-pose
  and intent-driven bone before the mixer, `play_clip` captures rest as the
  mixer's original state, and clip switches use a weight-sum-1 cross-fade.
  A final `clampHeadRelativeToChest()` caps the composed head/neck chain at
  ±50° yaw and ±35° pitch relative to the chest, after clips and intents.
- **Diagnosis numbers (MIMI2, degrees relative to chest):** idle 0/0; cursor
  far left/right ±12 yaw, top/bottom ±10 pitch; cursor corner 12.2 yaw / 9.9
  pitch / 1.6 roll; camera yaw 90/180 does not change head-relative angles;
  clip peaks (render-rate sampling) idle_a 2.1/1.0/1.0, idle_b 0.0/1.5/1.0,
  wave 4.0/0.0/2.0, nod 0/14.1/0, shake 6/0/0 (18 per frame), tilt 0/0/15.2.
  The worst composed case (shake + max intents) briefly reached 131 yaw /
  79 roll before the fix; a 1820-frame stress run after it held the final
  clamp at exactly 50 yaw / 35 pitch.
- **Zoom-to-cursor:** `zoom_at` projects the cached world position of a small
  humanoid-bone set (no skinned-mesh raycast), picks the nearest bone under the
  cursor, and applies the exact fixed-point dolly
  `T' = P + (T - P) * (z' / z)` so the point under the cursor stays put.
- **Pan** is stored in framing units along the camera's screen-right, screen-up
  and view direction, clamped to a 0.4-length vector, and persisted with the
  view.  Shift-drag pans; Ctrl or Alt drags orbit.  Ctrl+click keeps the touch
  poke until the pointer moves more than 4 px, at which point the touch is
  cancelled and the orbit starts.
- `PITCH_MIN/MAX` are ±80°, `ZOOM_MIN` is 0.08× the framing distance, and the
  near plane scales with the camera distance so a face-filling zoom does not
  clip.  The tray presets (`full_body`, `upper_body`, `face`, `hands`) compute
  their target in the page and run a 320 ms smoothstep tween inside the
  existing animation loop; the page emits `view_state` so Python persists the
  result.  Reset restores the configured view, including pan.
- Performance with an idle clip active and orbit/pan/zoom/preset commands at
  ~18/s (800×900 CSS, Intel D3D11): 48 FPS (the idle baseline for this display),
  0 long tasks, 0 bounds recomputes, apply ~0.08 ms, `vrm.update` ~0.5 ms,
  render ~0.9 ms per frame.

Step 16h VRM click-through:

- `web/vrm/avatar.js` renders the scene into a `WebGLRenderTarget` of at most
  192 px on the long side, at most every 100 ms, reads the alpha channel back
  with `readRenderTargetPixelsAsync` when the driver supports it, flips WebGL's
  bottom-up rows to top-down, packs 1 bit per pixel (MSB first) and emits
  `silhouette_mask` (`width`, `height`, `bits` base64, `viewport_width`,
  `viewport_height`, optional `coverage`/`hash`).  `avatar/vrm_protocol.py`
  validates it (including that the byte count covers width x height) and
  `avatar/silhouette.py` decodes, dilates, and point-tests it in window pixels.
- `gui/click_through.py` owns the policy: a pure debounced state machine plus
  the `WS_EX_TRANSPARENT` helper (`SetWindowLongPtrW` + `SetWindowPos` with
  `SWP_FRAMECHANGED | SWP_NOACTIVATE`).  `app.Pet` polls `QCursor.pos()` at
  ~30 Hz, treats the silhouette plus visible chrome and the resize strips as
  interactive, latches while a mouse button is held, and reads
  `vrm.click_through` / `vrm.click_through_margin_px` from `avatar.json`.
- The alternative `QWidget.setMask(QRegion)` path was measured with
  `tools/debug/bench_click_through.py`: ~5 ms per region rebuild (343 row
  runs) versus 1.6 us per polled point test.  It also changes the window shape
  on every pose change, which risks clipping/flicker, so the poll was chosen.

Step 16d VRM lip sync:

- `avatar/vrm_lipsync.py` is the VRM-only mouth shaper; the shared
  `lipsync.py` path remains renderer-neutral. It applies a hard cap
  (`vrm.mouth_max`, default 0.55), a noise gate (`vrm.mouth_floor`, default 0),
  a gain (`vrm.mouth_gain`, default 1) and dt-scaled attack/release time
  constants, so 30 and 60 fps produce the same series within half a tick.
- Silence closes to exactly 0 (a 0.004 snap) rather than a nonzero floor. The
  documented worst-case single-tick change is 0.25.
- A deterministic viseme is blended on top of `aa`: the gated loudness band
  picks `oh`, `ou`, `ih` or `ee` from a fixed cycle, skipping shapes the model
  does not have.  `aa + viseme <= mouth_max`.
- The mouth clock starts at `time.monotonic()` taken in the playback thread
  right after `pygame.mixer.music.play()`, not at bubble reveal, and
  `vrm.lip_sync_offset_ms` (default 0, may be negative) tunes the residual
  device latency.  When absent, `common.lip_sync_offset_ms` applies instead.
  `EVELYN_LIP_LOG=1` logs one line per sentence with the GUI queue lag.
- A sentence with no envelope keeps a capped random flap **only** when real
  audio played; a failed TTS, a cue part, or lip sync disabled keeps the mouth
  closed.

Step 16f VRM pose gestures (replacing Step 16e arm/talking VRMA):

- **Measured finger signs.**  Rotating each finger joint about its local `+Z`
  moves the fingertip toward the palm (palm-normal projection measured on
  `MIMI2.vrm`, both hands, all five fingers).  `config/vrm_hand_poses.json`
  stores the axis, sign, per-joint maximum, and a `0..1` curl per finger for
  the named poses `relaxed`, `open`, `fist`, `point`, `peace`, `thumbs_up`,
  `ok`, and `three`.  `avatar/vrm_hands.py` expands a pose into anatomical
  `left*/right*` bones, skipping any bone the loaded model lacks, and
  `HandPoseBlender` eases between poses with dt-scaled attack (40 ms) and
  release (120 ms) so 30 and 60 fps settle identically.
- **Layering.**  Arm/hand/talking gestures now use the Step 17 body-spec pose
  layer (`play_pose_timeline` / `stop_pose`); finger poses remain a separate
  additive layer sent as `set_intents.hand_pose`.  `avatar.js` resets every
  pose-managed bone to rest each frame and applies the pose layer on top, so a
  stopped pose does not stick and fingers do not fight a timeline.
- **Authored gesture timelines.**  `assets/poses/gestures/manifest.json` lists
  nine gesture timelines (`wave`, `explain`, `shrug`, `point`, `think`,
  `cheer`, `hug`, `count`, `heart`) and three talking timelines
  (`talking_1..3`).  `avatar/vrm_gestures.py` resolves files inside the
  gesture directory, validates every timeline through `body_spec.py`, and
  records `raised_arms`.  Starter poses are reused for `wave`, `shrug`,
  `count_three`, `heart_hands`, and `explain`; the others are authored in the
  same semantic control vocabulary.  Every timeline begins/ends at an explicit
  rest hold.  The 13 broken arm/talking `.vrma` files and their manifest entries
  were deleted outright (track-stripping would leave T-pose-relative shells and
  stale names); `tools/make_vrma_clips.py` now emits only `idle_a`, `idle_b`,
  `nod`, `shake`, and `tilt`.  Legacy clip names stay as gesture aliases so
  `caps.gestures` and `config/body_actions.json` `motion_any` continue to work.
- **Safety.**  `tests/test_vrm_arm_numeric.py` measures the real rig in Chromium
  for all 12 timelines on MIMI2 and the local red/white MIMI variant at t=0,
  first frame, mid, last frame, and fade-in/out.  Arms match rest within 1° at
  both ends (measured 0.00°), non-raised upper arms never approach T-pose more
  than rest, each gesture moves at least 5°, hand/head clearance stays >= 50 mm
  and hand/torso >= 40 mm (measured minima 0.172 m and 0.119 m on `hug`), and
  finger sign, pose-layer precedence, and the per-arm-joint clamp are checked.
  `tests/test_vrm_gestures.py` validates the manifest, aliases, raised-arm
  metadata, and strips.
- **Body tags.**  `config/body_actions.json` maps `wave`, `explain`, `shrug`,
  `point`, `think`, `cheer`, `hug`, `count`, and `heart` through
  `requires.motion_any`; `VrmRenderer` resolves matching tags and touch
- **Body tags.**  `config/body_actions.json` maps `wave`, `explain`, `shrug`,
  `point`, `think`, `cheer`, `hug`, `count`, and `heart` through
  `requires.motion_any`; `VrmRenderer` resolves matching tags and touch
  shortcuts to pose timelines before falling back to retained VRMA clips.
  `action_available()` hides a motion-gated action when the renderer does not
  advertise it; `caps=None` means no capabilities are known, so every action
  is unavailable and the BODY prompt is empty. `[count:3]` remains shorthand
  for the counting gesture.
- **Talking gestures.**  While speaking, with no body action and no gesture
  playing, `VrmRenderer` plays one `talking_1..3` pose timeline every 3–8 s
  (`vrm.talking_gestures_enabled`, `_min_s`/`_max_s`, `_gain`), waits for its
  duration to complete, never repeats back to back, suppresses gestures for
  1.5 s after touch, and interrupts on speech stop, body tags, or touch.
- **Performance** with the `wave` pose timeline looping in headed Chromium
  (640×800, Intel D3D11): 48.0 fps average and 48.0 fps minimum across three
  perf windows, 0 long tasks, 0 bounds recomputes
  (`tests/test_vrm_gesture_perf.py`, gated by `EVELYN_STEP16F_HEADED=1`).
  Headless Chromium uses SwiftShader here and renders ~8–10 fps, so the numeric
  pose tests stay functional while the fps gate follows the Step 17 opt-in
  headed convention.  Screenshot strips and the report are in `READMES/step16f/`.

Step 16i face-safe moods:

- VRoid presets are combined morphs: `happy` is one `Fcl_ALL_Joy` target that
  contains both eye-close and mouth-open shapes.  Morph-name overlap with
  blink/visemes therefore misses the conflict, and no bind can be stripped
  without losing the whole expression.
- At load, `web/vrm/avatar.js` projects each expression's morph deltas onto
  the blink and `aa` reference fields (1.0 = as closed as a blink / as open as
  `aa`), reports the map in `loaded.capabilities.expressionConflicts`, and
  forces `overrideBlink`/`overrideMouth` to `none` on every non-blink,
  non-viseme expression (reported as `expressionOverridePolicy`).
- `avatar/vrm_moods.py` applies `face_safe_weights()`: a mood's expression
  weights are scaled until eye closure is at most `1 - eye_open_floor` (0.8)
  and mouth opening is within the budget (0.08 while speaking, 0.35 idle),
  after the optional per-mood `speaking_max_weight`.  `config/vrm_moods.json`
  holds those numbers under `face_safe`.  Blink and lip sync are never scaled.
- `VrmRenderer` re-derives the target every tick (speaking changes the mouth
  budget) and logs one line when a mood is capped. The sprite fallback is
  unaffected.

Step 19 model-agnostic VRM poses:

- `web/vrm/avatar.js` captures `modelRestPose` from every loaded model's own
  normalized humanoid bone rotations at load and builds
  `effectiveRestPose = captured baseline + configured rest_pose offsets`.
  `applyPoseFrame`, resets, hand poses, intents, gesture timelines and clips
  all apply relative to that per-model effective rest.  Models are no longer
  assumed to match MIMI2's humanoid map.
- A pose, gesture, timeline, hand pose or intent that references a bone absent
  from the loaded humanoid skips only that bone and emits a visible
  `pose_notice` event (plus `console.warn`).  Python `body_spec.py`,
  `vrm_hands.py`, `pose_engine.js` and `vrm_renderer.py` record the same
  missing-bone skips; renderer logs are rate-limited and page notices are
  inspectable via `window.vrmPoseNotices()` / `renderer.pose_notices()`.
  Missing bones never abort the rest of a pose or leave other bones mid-pose.
- Model swaps clear all state tied to the previous model in both Python
  (`VrmRenderer.swap_model`) and JS (`clearModelState`: rest baseline/offsets,
  active pose/clip, hand pose, intents, expressions, notices, silhouette and
  caches) before the replacement captures its own baseline.
- Regression models: committed self-authored CC0-1.0 fixtures
  `tests/fixtures/synthetic_vrm0_sparse.vrm` (VRM 0.0, 17 bones, no
  upperChest/shoulders/fingers/eyes/jaw/toes) and
  `tests/fixtures/synthetic_vrm1_reduced.vrm` (VRM 1.0, 50 bones, no
  eyes/jaw/toes), generated by `tools/make_synthetic_vrm_fixtures.py`.  The
  full Step 16f numeric suite runs against MIMI2, both synthetic models and the
  optional local MIMI variant; `tests/test_vrm_model_agnostic_browser.py` and
  `tests/test_vrm_swap_numeric.py` cover missing-bone notices and mid-gesture
  swaps.  Details and per-model metrics are in `READMES/step19/REPORT.md`.

---

## Startup sequence

1. `.env` and `config/personality.json` load through `core.config`.
2. Logging is configured once (INFO, rotating; `EVELYN_LOG_LEVEL=DEBUG` opt-in).
3. `Config` validates the persona and runtime state.
4. Whisper is initialized cache-first (`local_files_only=True`); a true cache miss
   downloads normally.
5. When vector memory is enabled, the startup sync mirrors facts and current
   summaries into `evelyn_memories` using stable `fact:*` / `summary:<date>` IDs.
6. The speaker and model clients are created.
7. The GUI builds the Pet, connects the bus, starts the idle/proactive timer, and
   optionally starts the wake-word thread.

The app exits through `VoiceCompanion.shutdown()`, which flushes the session to
the episode log and writes the daily summary when enabled.

---

## Conversation contract

A turn moves through these stages:

1. **Input** - microphone (with VAD/endpointing) or typed text; screen capture
   may be attached to the next turn when armed.
2. **Prompt assembly** - persona, feature-owned prompt blocks, selected memory
   facts/summaries/vectors, agenda/circadian/thread context, web snippets, and
   any pending vision image. `VoiceCompanion.build_messages()` is the single
   assembly point; it records per-section estimates and applies the optional
   oldest-history budget without changing the in-memory history.
3. **Generation** - `ModelInterface.stream_chat()` yields chunks.
4. **Parsing** - mood tags are separated from text; body-control mode parses
   sentence tags and narration; self-written `{{remember: ...}}` notes are
   stripped from display and harvested after the turn.
5. **Delivery** - each sentence is queued for TTS; narration is display-only;
   the GUI receives incremental text, mood, body, and status signals.
6. **Persistence** - the turn is appended to the dated episode file; after the
   configured threshold, older history is summarized.

TTS failure is non-fatal: the Speaker retries once, then calls
`on_tts_failure`; the GUI shows a rate-limited, display-only note and keeps the
reply in the bubble. The model window is never moved or resized by the note.

---

## Memory model

There are four layers, each with one source of truth:

| Layer | Location | Owner |
|---|---|---|
| Durable facts | `config/memory.json` | `MemoryManager` |
| Daily transcripts | `config/episodes/YYYY-MM-DD.json` | `MemoryManager` |
| Daily summaries | `config/episodes/summaries.json` | `MemoryManager` |
| Vector index | `memory_store/` collection `evelyn_memories` | `memory/vector_store.py` |

The JSON files and episodes are the source of truth. Startup synchronization
adds missing vectors and prunes stale ones; `/forget` clears both flat facts and
their vectors. `tools/memory_doctor.py` reports drift without writing. Archived
Marin-era transcripts live under `config/archive/` and are not loaded.

---

## Prompt ownership

`config/personality.json` is the character card and is not edited for feature
work. Feature prompt text belongs in feature-owned YAML:

- `config/aliveness.yaml` - turn shape, listening, narration, opinions, memory
  notes, question guard.
- `config/verbosity.yaml` - reply length policy.
- `config/circadian.yaml`, `agenda.yaml`, `threads.yaml`, `interruption.yaml` -
  contextual prompt lines.
- `config/websearch.yaml` - search limits, not prompt voice.
- `config/prompt_budget.yaml` - size caps and observability knobs only; it
  contains no prompt text.

Prompt-quality changes are measured before they are kept. The cadence ruler
(`tools/measure_cadence.py`) reports question rate, narration, one-word beats,
and self-notes after stripping non-spoken text. The prompt ruler
(`tools/measure_prompt.py`) reports per-turn size, section totals, trim counts,
and provider usage from `logs/evelyn.log` without reading prompt text.

---

## GUI geometry contract

- The speech bubble is on the **left** of the model, with a **2 px** gap.
- The bubble is narrower than the face and semitransparent.
- Showing or hiding the bubble, typing indicator, status pill, or voice-failure
  note must not move or resize the model window.
- `Pet._apply_layout()` owns face size, window size, bubble rectangle, and
  hit-test masks. `gui/widgets.py` only paints its assigned rectangle.
- `FaceLabel` and `TouchZoneOverlay` read live geometry from the parent `Pet`.

Tests in `tests/test_bubble_side.py`, `tests/test_headless.py`, and
`tests/test_vision.py` lock these contracts.

---

## Control panel (Step 18a)

The control panel is generated from `config/settings_schema.json`, not
hand-written HTML. Each setting has one id, group, type, default, storage
location, one-line description, apply mode (`live` or `restart`), and optional
advanced flag; buttons use `storage.kind = action`.

Data flow:

- `gui/panel_window.py` creates a normal `QMainWindow` + `QWebEngineView` and
  starts `gui/panel_server.py` on `127.0.0.1` with port 0 and a per-session
  `secrets.token_urlsafe(32)`.
- The server injects the token into `web/panel/index.html`; every `/api/*`
  request must send `X-Panel-Token`, and a present `Origin` must be the same
  host:port. Static responses carry CSP, no-store, and no CORS.
- `gui/panel_bridge.py` owns apply/reset/undo/action/status. It validates
  through `core/settings.py`, writes through the storage-specific atomic
  writers, then calls the matching app setter for live changes. Restart
  settings are only written and flagged.
- `core/settings.py` supports `avatar`, `personality`, `state`, `json`, `env`,
  `none`, and `action` storage. Unknown keys are preserved; secrets are
  write-only, masked in state, and written only to `.env`.
- Closing the panel stops the HTTP server and destroys the web view. The page
  has no background polling; there are no panel-owned timers, so an idle pet is
  unaffected.

Calibration reads the current model profile for framing and expression tags;
preview uses `VrmRenderer.preview_expression`, and saving a tag writes back to
the model profile, not tracked config. The Studio tab launches Body Studio and
Photo Booth through the same local `studio_server`, and the Avatar tab's View
card exposes the tray View angles, framing presets, reset, turntable,
performance overlay and click-through controls in one place. The Lighting tab
groups the VRoid-style key-light sliders/color picker and the ambient, fill and
rim support lights; every change reaches the live VRM page and persists in
`avatar.json`. Color settings use the `color` schema type and a native color
input with a hex readout.

Tests: `tests/test_settings_schema.py`, `tests/test_panel_bridge.py`,
`tests/test_panel_server.py`, `tests/test_panel_playwright.py`. Screenshots:
`READMES/step18a/`.

---

## Failure policy

| Failure | Behavior |
|---|---|
| Gemini unavailable | Retry transient 429/5xx, then fall back at turn granularity (`gemini -> ollama`, only configured providers); safety-blocked/empty Gemini replies fall back likewise; in-character error if none works |
| Stop sequences configured | Gemini receives up to five; Ollama keeps the list |
| Whisper cache miss | Download once, then use local cache |
| TTS timeout | 30 s cap, one retry, then visible display-only note |
| Prompt over budget | Oldest outgoing history is trimmed; system/persona text is never cut |
| Vector store unavailable | Degrade to JSON memory, log once |
| VRM model/runtime missing or init failure | Sprite fallback; no crash |
| Missing optional config | Safe defaults; malformed config logs a warning |

---

## Testing and extension rules

- Run the full gate after every change:
  `.\.venv\Scripts\python.exe -m pytest tests/ -q`.
- Add focused tests for new pure logic and for GUI geometry contracts.
- Keep feature-owned config and prompt text out of `personality.json`.
- Archive old data; never delete user data during a cleanup or migration.
- Keep code and documentation files on CRLF line endings in this repository.
- Prefer small modules with one responsibility; `src/gui/` is the preferred home
  for new Qt-only widgets and background helpers.

For the behavior-state math, gaze rules, motion budget, and semantic VRM intent
integration details, see [BEHAVIOR_DIRECTOR.md](BEHAVIOR_DIRECTOR.md).
