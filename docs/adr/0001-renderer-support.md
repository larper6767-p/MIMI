# ADR 0001 — Renderer support policy

- **Status:** Accepted
- **Date:** 2026-12-13
- **Step:** 16g

## Context

Evelyn can draw her body with three different backends:

1. **VRM** — a glTF/VRM model rendered by three.js + three-vrm in an embedded
   web view (`web/vrm/`), driven by a JSON protocol. It is the newest backend
   (Steps 10–17) and the only one with semantic body controls, hand poses,
   pose timelines, collision guards and the Web Studio.
2. **Live2D** — the original backend (`live2d-py` + PySide6 OpenGL). It works
   and has a large feature surface (motions, physics, face tracking, touch
   zones, moods), but it is built on a native runtime with fragile
   platform-specific behaviour.
3. **Sprite** — a static image sequence fallback that needs no 3D runtime and
   no model files.

Maintaining feature parity across three renderers is what caused most of the
recent animation regressions: each new gesture, pose or gaze feature had to be
implemented, tested and goldened twice or three times, and Live2D-only state
(canvas format, native copies, golden pixel buffers) broke on machines without
the native runtime.

## Decision

- **VRM is the primary renderer.** New animation, body, gaze, expression and
  studio work targets VRM first. Features may ship on VRM before Live2D.
- **Live2D is supported, but frozen.** It keeps working and receives **bug
  fixes only** — no new animation features, no new poses/gestures, no schema
  changes. Its goldens and behaviour are regression tests, not a roadmap.
- **Sprite is the fallback.** It must keep rendering when neither 3D backend
  is available (no GPU, no model files, unsupported platform). It is not a
  target for animation features beyond what already exists.

The renderer protocol (`src/avatar/renderer.py`) stays renderer-agnostic so
this policy can change without touching callers.

## Consequences

- New work has one place to land (VRM), which simplifies tests and avoids
  triple implementation.
- Live2D bugs are still fixed, but a Live2D-specific feature request should be
  treated as out of scope unless it is a regression.
- Sprite mode intentionally degrades gracefully: missing VRM/Live2D assets
  never block startup.
- The ADR must be revisited if Live2D becomes the only working backend on a
  supported platform, or before any large Live2D feature is started.
