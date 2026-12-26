"""Renderer-agnostic avatar layer.

Pure-Python modules in this package (``config``, ``intents``, ``renderer``,
``factory`` and the VRM mapping helpers) must not import Qt or a browser
runtime.  Qt/browser adapters such as ``vrm_widget`` and ``vrm_renderer`` are
imported only by GUI code.  Renderer configuration lives in
``config/avatar.json`` and ``config/avatar_maps/vrm.json``.
"""
