# Character assets

`characters/marin/` is retained for compatibility with the installed Live2D
model assets. It is an asset directory, not a character profile. The active
character and all active data are Evelyn.

`characters/MIMI2.vrm` is the author's own VRM 1.0 model, included in this
repository with permission for free distribution. It is not one of the
third-party Live2D assets.

The Live2D model is optional and license-dependent. `tools/build_release.py`
excludes `characters/` by default; `--with-model` includes the whole tree, so
check the Live2D license first. The author-owned `MIMI2.vrm` itself is free to
distribute.

Do not rename the model directory without updating the Live2D configuration
and release tooling. The app falls back to sprite mode when the model is
missing.
