# Step 20 report - remove Live2D completely

Date: 2026-12-24
Branch: `step20-remove-live2d` (from `origin/main` at `f28d996`)
Status: implemented, tested, and opened as an unmerged PR

## What changed

### Removed Live2D implementation, assets, tools, tests, and dependencies

- **45 tracked files / 46,944 deleted lines** were removed across the step.
  - Implementation: `src/live2d_face.py`, `src/motion3_player.py`,
    `src/avatar/live2d_map.py`, `src/core/drag_physics.py`,
    `src/emotion/controller.py`.
  - Configs: `config/live2d.json`, `config/live2d_moods.json`,
    `config/avatar_maps/live2d.json`, `config/emotions.yaml`,
    `config/drag_physics.json`.
  - Tools/diagnostics: `tools/live2d_preview.py`,
    `tools/debug/diagnose_live2d.py`, `tools/debug/diagnose_motion.py`,
    `tools/debug/test_live2d_minimal.py`; `diagnose.bat` now runs the doctor.
  - Tests/fixtures: `tests/test_avatar_live2d.py`,
    `tests/test_avatar_widget_golden.py`, `tests/widget_golden_scenario.py`,
    `tests/test_drag_physics.py`, `tests/test_preview_tool.py`,
    `tests/test_emotions.py`, `tests/test_phase0.py`, `tests/test_phase1c.py`,
    and the three Live2D golden JSON fixtures.
  - Assets: the complete `characters/marin/live2d/` directory was deleted per
    explicit user confirmation ("Delete folder completely"). Git recorded
    **20 tracked files / 39,160,288 bytes (~39.2 MB)** there (3 binary assets
    plus 17 JSON/text files); any ignored files in the folder were removed too.
- Dependency/diagnostic references removed from `requirements.txt`,
  `requirements.lock`, `requirements-ci.txt`, `pytest.ini`, `diagnose.bat`, and
  `tools/build_release.py`.
- Only remaining `live2d` token in active source/config is the intentionally
  defensive migration guard in `src/avatar/config.py` that drops a stale
  top-level `live2d` config section. Historical documentation/changelog entries
  retain historical mentions by design.

### Renderer/config/factory simplification

- `src/avatar/config.py` now assumes the nested VRM default, accepts only
  `vrm` and `sprite`, maps `sprites`/unknown/legacy `live2d` to `sprite`, drops
  stale top-level `live2d`, and ignores legacy flat `live2d.json`.
- `config/avatar.example.json` and `config/settings_schema.json` default to
  `vrm`; the schema offers only `vrm`/`sprite` and `avatar.drag_physics` was
  removed from schema and `web/panel/panel.js`.
- `src/avatar/factory.py` is explicit `vrm -> sprite (None)`. A missing model
  (including the default `characters/MIMI2.vrm`), missing runtime, or init
  failure returns `None` without importing the VRM web widget; no Live2D
  builder exists.
- `src/doctor.py`, `src/gui/art.py`, and release tooling use VRM/sprite only.
  Release builds without `--with-model` write a clean `renderer: "sprite"`
  config and exclude `characters/`; VRM model licensing text replaces Live2D
  diagnostics/model-license messaging.

### Semantic rendering and no-caps default

- `Capabilities` drops `raw_params`, `fx`, and `supports_motion_files`;
  `AvatarRenderer` drops `set_drag_physics_enabled`; `avatar.intents` drops
  the `raw.*` escape hatch and helper functions. `vrm_map` drops unknown
  intents generically.
- `config/body_actions.json` uses renderer-neutral `intents` plus
  `expression_any` requirements (e.g. blush aliases include `Fcl_ALL_Blush`),
  semantic gaze/gesture/look intents, eye-open requirements for wink, and
  `requires.motion_any` for motion gestures. No raw Live2D params or `.exp3`
  references remain.
- `src/behavior_director.py` emits only `DIRECTOR_INTENTS`; touch eye/lean
  reactions use semantic `eye.*.open`, `head.roll`, `head.pitch`, and
  `body.pitch`. The old VRM raw-eye delta translation was removed.
- `src/body_tags.py` implements the new no-caps contract:
  - `caps=None` means no renderer capabilities are known (sprite fallback,
    pre-load, or no model): `action_available()` is false for every action
    (including requirement-free entries);
  - `build_body_prompt(..., None)` returns `""`;
  - `extract_tags(..., caps=None)` drops non-mood action tags, while mood tags
    remain independent;
  - there is no legacy Live2D/raw-param prompt branch.
- `src/app.py` uses runtime renderer readiness (`Pet._has_renderer` and
  companion capabilities) for BODY/state prompt gating; a missing/failed model
  does not inject body or state prompt sections. `_resolve_body_actions` emits
  renderer-neutral action dicts with `intents`/`expression_any`.

### Tests added/updated and docs

- Added `tests/test_app_startup_fallback.py`:
  - a fresh subprocess starts `Pet` with `renderer: "vrm"` and a missing model
    file and verifies the sprite `FaceLabel` is used, `_has_renderer` is false,
    `_is_vrm()` is false, no body-ready state is reported, no Live2D repo
    modules are importable, and neither `live2d`, `live2d_face`, nor `OpenGL`
    was imported;
  - the missing-model check must short-circuit before `avatar.vrm_widget` /
    `avatar.vrm_renderer` imports;
  - verifies removed Live2D files/requirements are absent.
- Updated renderer/config/factory/body-prompt/state-prompt/config-watch/intents/
  body-stats/phase1/touch/director/touch-reactions/framing/headless/panel/
  VRM/release/aliveness tests and test doubles for the new schema, gating, and
  semantics.
- Rewrote `docs/adr/0001-renderer-support.md` for complete removal and no-caps
  semantics, and updated `README.md`, `READMES/README.md`,
  `READMES/README_FIRST.md`, `READMES/ARCHITECTURE.md`,
  `READMES/BEHAVIOR_DIRECTOR.md`, `READMES/CHANGELOG.md` (Step 20 entry),
  `CONTRIBUTING.md`, and `characters/README.md`.

## Preserved unrelated work

- `config/personality.json` remains modified only by its pre-existing local
  change (`whisper_model: small`) and is **not staged or committed**.
- `src/app.py` pre-existing local hunks were preserved in the working tree but
  excluded from this commit by staging the Step 20-only version:
  `self._notify_user = None` initialization, the `main()` `ART_DIR`/`pet`
  ordering move, and the vision warning `model_name` getattr guard. The
  working tree still contains those four hunks against the commit index.
- Existing ignored `.env`, local `config/avatar.json` (updated in place to
  remove its stale `live2d` section), logs, and unrelated files were untouched
  or ignored.

## Verification

- Focused Step 20 batches were run during implementation (including the
  config/renderer/body-prompt/state/factory/intents/director/touch/phase1/
  panel/VRM/headless/framing/doctor/startup-fallback files); after the final
  fixes `tests/test_avatar_intents.py` passed 5/5 and the final full run below
  covered all updated tests.
- Final full suite excluding the known local-config file:
  `pytest -q --ignore=tests/test_whisper_turbo.py`:
  **1457 passed, 4 skipped in 385.09s (6:25)**
- `tests/test_whisper_turbo.py` alone: **6 passed, 2 failed**
  (`test_auto_gpu_resolves_to_turbo`, `test_pin_reappearing_on_reload_re_resolves`)
  because the pre-existing uncommitted local `config/personality.json` pins
  `whisper_model: small` instead of the default `large-v3-turbo`; this is
  unrelated to Step 20 and was not changed.

## Not done / could not verify

- Did not run a headed/manual GUI smoke of the real VRM model, microphone,
  speakers, or network providers; automated headless/offscreen tests cover
  startup, sprite fallback, renderer protocol, and pure logic. Four optional/
  data-dependent tests remain skipped by design (two live aliveness data tests,
  Studio headed perf, VRM gesture headed perf).
- Did not uninstall already-installed `live2d`/`OpenGL` packages from the local
  `.venv`; removal is from repository code and dependency manifests, and the
  fresh-process startup test confirms neither package is imported or reachable
  through repo modules. (The local environment may still contain stale
  site-packages until a fresh venv is created from the updated lock file.)
- Did not rewrite historical reports/screenshots (`READMES/FOUNDATION_AUDIT.md`,
  `READMES/VRM_PHASE1_INVENTORY.md`, old step reports, historical CHANGELOG
  sections) beyond the active docs and the new Step 20 changelog entry.
- PR is intentionally open and unmerged, per instructions.
