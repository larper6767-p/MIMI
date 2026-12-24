# Character assets

`characters/MIMI2.vrm` is the author's own VRM 1.0 model, included in this
repository with permission for free distribution. It is the primary 3D model
used by Evelyn.

`tools/build_release.py` excludes `characters/` by default so model licensing
can be checked before redistribution; `--with-model` includes the whole tree.
Without the model the app starts cleanly on the sprite fallback.

The Live2D model and its `characters/marin/live2d/` assets were removed in
Step 20. There is no Live2D runtime, config, or fallback dependency.
