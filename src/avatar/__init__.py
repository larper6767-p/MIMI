"""Renderer-agnostic avatar layer (Phase 1).

Modules in this package are pure Python: they must not import Qt, OpenGL, or
the live2d runtime.  Renderer-specific parameter names and signs live in
``config/avatar_maps/`` and are loaded by ``avatar.live2d_map``.
"""
