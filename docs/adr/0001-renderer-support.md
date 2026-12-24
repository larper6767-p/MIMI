# ADR 0001 - Renderer support policy

- **Status:** Accepted
- **Date:** 2026-12-24
- **Step:** 20 (supersedes the Step 16g frozen-Live2D policy)

## Context

Evelyn originally had three renderer backends: VRM (three.js/three-vrm in an
embedded web view), Live2D (native `live2d-py` + PySide6 OpenGL), and a static
sprite fallback. Keeping Live2D alongside VRM duplicated animation, body,
gesture, expression, touch, and testing work, and left a native runtime and
large model assets in the dependency and release surface. Step 20 audited and
removed that implementation completely rather than freezing it.

## Decision

- **VRM is the sole 3D renderer.** New animation, body, gaze, expression, touch,
  and Studio work targets VRM only.
- **Sprite is the sole fallback.** It is independent of Live2D and VRM gets to
  it explicitly: a missing or invalid VRM model, unavailable VRM runtime, or
  renderer initialisation failure returns `None` from the factory and the app
  draws sprites. Unknown or legacy renderer config values also map to sprite
  (the default config value is `vrm`).
- **Live2D is removed.** Its Python modules, Qt/OpenGL widget path, configs,
  maps, tools, tests, goldens, diagnostics, dependencies, and character assets
  are deleted. Historical build notes may mention Live2D, but no active code,
  config, tool, or test reaches it.
- **`config/avatar.json` accepts only `vrm` and `sprite`.** Normalisation maps
  `sprites`, unknown values, and stale `live2d` values to `sprite`, drops the
  removed ``live2d`` section, and ignores a legacy flat `live2d.json`.
- **Body actions and director output are semantic.** `config/body_actions.json`
  uses semantic `intents` plus `expression_any` requirements; the behavior
  director emits only `DIRECTOR_INTENTS` (no native parameter names and no
  `raw.*` namespace). The VRM map owns bone signs and clamping.
- **`caps=None` means no renderer capabilities are known.** This is the
  sprite-fallback, pre-load, and no-model state. `action_available()` is false
  for every action (including requirement-free entries), `build_body_prompt()`
  returns an empty string, and `extract_tags()` drops non-mood action tags.
  Mood tags remain independent and continue to resolve. There is no legacy
  prompt or "assume Live2D" branch.
- **The renderer protocol stays renderer-agnostic.** `AvatarRenderer` and
  `Capabilities` carry only what is needed for VRM plus generic callers; the
  removed Live2D fields and drag-physics hook are gone.

## Consequences

- Startup with no VRM model is a clean, tested sprite fallback: the missing
  model is detected before any VRM web widget is imported, `_has_renderer` is
  false, and no Live2D or OpenGL modules are loaded or reachable.
- `config/body_actions.json` must express requirements in VRM-generic semantic
  terms (`intents`, `expression_any`) rather than native parameter names.
- Sprite mode degrades gracefully and never blocks startup; it has no body
  intent path.
- Historical reports (`READMES/CHANGELOG.md`, old step reports and the pre-Step
  20 audits) are documentation only and are not active support claims.
