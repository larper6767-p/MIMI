# Step 20 audit — Live2D removal inventory

Date: 2026-12-24
Branch: `step20-remove-live2d` (created from `origin/main` at `f28d996`, after
PR #40 and PR #41 merged).

This audit was written **before deleting any files**.  A case-insensitive grep
for `live2d|motion3|marin|Cubism|model3\.json|moc3` found **984 matching lines
in 107 tracked files** (106 project files plus one unrelated string match in
`web/vendor/three/build/three.core.js`).  The broad `marin` search also finds
archived memory/reference text and historical reports; those are categorized
below rather than treated as Live2D runtime references.

## 1. Live2D implementation and dependency

| File | Lines | Role / action |
|---|---:|---|
| `src/live2d_face.py` | 1661 | Native Live2D/Cubism widget, OpenGL painting, motion3 playback, parameter writes, drag physics, actions, moods. **Delete.** |
| `src/motion3_player.py` | 291 | Cubism `motion3.json` curve player used only by `live2d_face.py`. **Delete.** |
| `src/avatar/live2d_map.py` | 337 | Live2D intent↔`Param*` map; used by `live2d_face.py`, `src/app.py` action translation, and `src/body_tags.py`. **Delete; replace action data with semantic intents.** |
| `src/core/drag_physics.py` | 336 | Live2D-only inertia on the Cubism physics rig; used only by `live2d_face.py`. **Delete along with its feature/menu/config.** |
| `src/emotion/controller.py` | 163 | Mood→Live2D expression controller consumed only by `live2d_face.py`. **Delete; VRM owns moods through `vrm_moods.py`.** |
| `src/avatar/factory.py` | 341 | `vrm → live2d → sprite` builder, `_load_live2d`, `_build_live2d`, `live2d_available`, `configure_opengl_format` (Live2D wrapper). **Collapse to VRM → sprite.** |
| `src/avatar/renderer.py` | 177 | Protocol docs mention Live2D as first implementation; remove Live2D-only drag-physics method/doc wording where safe. |
| `src/app.py` | 5254 | 126 matching lines: legacy config load, `live2d_available` probe, `_CFG_LIVE2D`, `_live2d_*`, `_use_live2d`, Scene1 hotkey/menu, frame editor, live2d mood set, drag-physics menu, motion3/frame tooling, etc. **Adapt to VRM/sprite.** |
| `src/body_tags.py` | 823 | Default Live2D model dir for `.exp3` refs; `builtin_map().params_to_intents(params)` fallback. **Adapt to semantic intents/expression names.** |
| `src/doctor.py` | 718 | `check_renderers` probes `live2d` module and `characters/marin`. **Collapse to VRM/sprite.** |
| `src/gui/art.py` | 120 | Default sprite art dir is `characters/marin`; doc says Live2D optional. **Point fallback sprite dir at a generic location and update doc.** |
| `src/avatar/__init__.py`, `vrm_moods.py`, `vrm_lipsync.py`, `vrm_renderer.py`, `src/behavior_director.py`, `src/behavior_state.py`, `src/core/{audio,config,framing,touch}.py`, `src/emotion/mood_delivery.py`, `src/memory/vector_store.py` | — | Comments/docs refer to Live2D/legacy names or `motion3` no-ops; audit/update doc wording where active. Archived `marin_memories` in vector_store stays intentionally untouched. |

### Dependencies / diagnostics / tools

| File | Lines | Finding / action |
|---|---:|---|
| `requirements.txt` | 65 | `live2d-py` dependency and Live2D/Cubism comments. **Remove dependency.** |
| `requirements.lock` | 33 | Pins `live2d-py==1.0.0`. **Remove lock entry.** |
| `requirements-ci.txt` | 17 | Comment mentions `live2d-py` as skipped native runtime. **Update.** |
| `tools/live2d_preview.py` | 1370 | Live2D preview/frame/mood tuning tool. **Delete.** |
| `tools/debug/diagnose_live2d.py` | 97 | Live2D diagnostics. **Delete.** |
| `tools/debug/diagnose_motion.py` | 101 | Live2D `motion3`/mood diagnostics. **Delete.** |
| `tools/debug/test_live2d_minimal.py` | 231 | Minimal `live2d-py` rendering smoke. **Delete.** |
| `tools/build_release.py` | 283 | Release exclusions/defaults reference Live2D assets and diagnose tool. **Simplify.** |
| `diagnose.bat` | 30 | Runs `tools/debug/diagnose_live2d.py`. **Update/remove that command.** |
| `pytest.ini` | 10 | Marker description mentions native Live2D runtime. **Update.** |

## 2. Configuration

| File/path | Lines/bytes | Finding / action |
|---|---:|---|
| `config/live2d.json` | 51 lines | Legacy flat config. **Delete.** |
| `config/live2d_moods.json` | 230 lines | Live2D parameter-heavy mood map. **Delete.** |
| `config/avatar_maps/live2d.json` | 144 lines | Live2D intent/param map. **Delete.** |
| `config/emotions.yaml` | 47 lines | `.exp3` emotion expression map for `emotion.controller`. **Delete.** |
| `config/drag_physics.json` | 134 lines | Live2D physics overlay tuning. **Delete.** |
| `config/avatar.example.json` | 78 lines | `"renderer": "live2d"` plus whole `"live2d"` section. **Change default to VRM, remove section.** |
| `config/avatar.json` (local, ignored by git) | 78 lines | Local runtime config currently `"renderer": "vrm"` but still contains `"live2d"` section. **Remove section in place; do not commit ignored file.** |
| `config/body_actions.json` | 86 lines | Uses Live2D raw `params` (`ParamSwitch*`, `ParamAngle*`, `ParamEyeBall*`) and no explicit `intents` for look actions, which routed through `live2d_map`. **Replace with semantic `intents`/`expression_any` only; keep renderer-agnostic actions.** |
| `config/settings_schema.json` | 899 lines | Renderer options include `live2d`; descriptions mention Live2D; `avatar.drag_physics` setting. **Remove Live2D option/section and drag physics setting.** |
| `config/behavior_state.json`, `config/touch_reactions.json`, `config/vision.yaml`, `config/memory.yaml`, `config/vrm_moods.json` | — | Comments only (e.g. named model/tools/archive). **Update active wording where needed.** |
| `config/avatar_maps/vrm.json` | — | No Live2D reference; kept. |

## 3. Character assets (confirmation required before deleting)

`characters/marin/live2d/` contains **22 tracked files, 39,173,188 bytes
(~39.2 MB)**, including a real Live2D model bundle:

- `简.moc3` (8.69 MB), `简.model3.json`, `简.cdi3.json`, `简.physics3.json`,
  `简.vtube.json`, `简.png` (424 KB), `简.8192/texture_00.png` (29.82 MB)
- `Scene1.motion3.json`, all expression `.exp3.json` files (右手, 左手, 星星眼,
  泪, 爱心眼, 生气, 白眼, 脸红, 脸黑, 血), `items_pinned_to_model.json`,
  `按键.txt`

This is a complete model/motion/expression asset set, clearly potentially
useful for the user's separate future 2D project.  **Do not delete until the
user confirms** whether to delete the files or keep them locally while
untracking them from this repo.  `characters/README.md` also documents the
assets and must be updated.  `characters/MIMI2.vrm` is the author-owned VRM
and stays.

## 4. Tests and golden fixtures

Live2D-only tests/fixtures to delete:

- `tests/test_avatar_live2d.py` (373 lines)
- `tests/test_avatar_widget_golden.py` (133 lines)
- `tests/widget_golden_scenario.py` (341 lines)
- `tests/fixtures/widget_step2_golden.json`
- `tests/fixtures/widget_step7c_golden.json`
- `tests/test_drag_physics.py` (229 lines)
- `tests/test_preview_tool.py` (245 lines)
- `tests/test_emotions.py` (167 lines)
- `tests/test_phase0.py` (Live2D procedural tick tests)
- `tests/test_phase1c.py` (Live2D body action tests)

Mixed tests needing adaptation/assertions removed:

- `tests/test_avatar_config.py` (legacy `live2d.json` fallback cases; keep
  nested schema tests)
- `tests/test_avatar_config_watch.py` (`live2d.json` frame watch/`_use_live2d`)
- `tests/test_avatar_factory.py` (`_LIVE2D_BUILDER`, fallback to Live2D)
- `tests/test_avatar_renderer.py` (`Live2DWidget` conformance; protocol list)
- `tests/test_avatar_intents.py` (Live2D map tests; keep pure intent tests)
- `tests/test_avatar_renderer.py`, `tests/test_behavior_director_intents.py`
  (Live2D map translation checks)
- `tests/test_body_prompt.py` (`caps=None` legacy Live2D prompt / raw Live2D
  param capability assumptions)
- `tests/test_build_release.py` (Live2D files/defaults)
- `tests/test_framing.py` (Live2D face/frame-editor assertions)
- `tests/test_headless.py` (`test_live2d_shift_and_ctrl_dispatch_is_unchanged`)
- `tests/test_state_prompt.py` (`live2d_moods.json`, `_LIVE2D_AVAILABLE`,
  `_FACE_RENDERER` gating)
- `tests/test_touch_reactions.py` (`live2d_face.py` source tripwire)
- `tests/test_vrm_moods.py` (compares mood names against `live2d_moods.json`)
- `tests/test_vrm_renderer.py` (factory fallback to Live2D assertions)
- `tests/test_vrm_swap.py` (`_live2d_moods` assertions)
- `tests/test_aliveness.py` (live config file existence lists)
- `tests/fakes.py` (docstring/drag-physics method)
- Doc-only references in `tests/test_inline_bubble.py`,
  `tests/test_behavior_director.py`, `tests/test_behavior_state.py`,
  `tests/test_touch.py`, `tests/test_vrm_animation.py`,
  `tests/test_whisper_turbo.py`.

Intentionally retained pure tests/fixtures: `tests/fixtures/director_intents_golden.json`
is behavior-director intent data; update/check alongside
`test_behavior_director_intents.py`.

## 5. Menus and UI

In `src/app.py`:
- Scene1 motion hotkey / right-click Play/Stop Scene1 entries
- Live2D frame editor + "Model frame…" / "Reset model frame" / frame drag/zoom
  paths that depend on `live2d_preview.py`/Live2D framing
- Drag physics right-click toggle

In `web/panel/panel.js`:
- `avatar.drag_physics` setting live-switch whitelist entries (and schema
  entry).
- Settings schema renderer dropdown `live2d` option.

Renderer node selection (`avatar.renderer` in `config/settings_schema.json`)
must offer only VRM and Sprite fallback.

## 6. Documentation / historical mentions

Active docs to update:

- `docs/adr/0001-renderer-support.md` — supersede “Live2D frozen” with
  removed, VRM primary + sprite fallback.
- `README.md`, `READMES/README.md`, `READMES/ARCHITECTURE.md`,
  `READMES/CHANGELOG.md`, `READMES/BEHAVIOR_DIRECTOR.md`,
  `CONTRIBUTING.md`, `characters/README.md` — remove active Live2D setup,
  asset, dependency, renderer, tool and menu instructions; add removal entry.
- `diagnose.bat` help text if it mentions Live2D.

Historical/archive reports and screenshots containing old Live2D references
(`READMES/FOUNDATION_AUDIT.md`, `READMES/VRM_PHASE1_INVENTORY.md`,
`READMES/step16f/REPORT.md`): audit-listed; historical reports are not
rewritten unless an active statement is misleading.

## 7. Non-Live2D work preserved

- `config/personality.json` is an unrelated pre-existing local modification
  and must remain uncommitted/untouched.
- `src/app.py` already has unrelated local uncommitted hunks in this working
  tree (`self._notify_user`, `ART_DIR`/`pet` ordering in `main()`); preserve
  those hunks and avoid committing them accidentally.
- Existing stashes and `.env` are untouched.


## 8. Confirmation and removal outcome

- The user explicitly confirmed: **"Delete folder completely."**
- The entire `characters/marin/live2d/` directory was removed. Git records
  **20 tracked files, 39,160,288 bytes (~39.2 MB)** deleted there (3 binary
  assets plus 17 JSON/text assets); any ignored files in that folder were
  removed with it. The pre-deletion audit's "22" estimate included
  locally-visible/ignored entries and is corrected by this tracked-file count.
- In total Step 20 removed **45 tracked files / 46,944 deleted lines** across
  implementation, configs, tools, tests/goldens/fixtures, and assets.
- All active code/config/tool references were removed. The only remaining
  `live2d` string under `src/`, `config/`, `tools/`, or active web UI is the
  migration guard in `src/avatar/config.py` that drops a stale top-level
  `live2d` section. Active docs mention Live2D only to document removal or the
  new `sprite` migration behavior; historical reports and changelog entries
  remain historical records.
- Verification: focused Step 20 tests passed, and the full suite excluding the
  pre-existing local-config `tests/test_whisper_turbo.py` passed (see
  `REPORT.md` for exact counts and limitations).
