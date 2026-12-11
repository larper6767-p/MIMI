"""Renderer-agnostic avatar layer (Phase 1/2).

Pure-Python modules in this package (``config``, ``intents``, ``live2d_map``,
``renderer``, ``factory``, and ``vrm_protocol``) must not import Qt, OpenGL, or
the live2d runtime.  Qt adapters such as ``vrm_widget`` are imported only by
GUI code.  Renderer-specific parameter names and signs live in
``config/avatar_maps/`` and are loaded by ``avatar.live2d_map``.
"""
