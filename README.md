# Evelyn

**Model credit:** MIMI2 by BORI, made in VRoid Studio.

Evelyn is a desktop AI companion with voice input, an LLM brain, text-to-speech,
persistent memory, and a Live2D/VRM/sprite pet.

## Start here

| how to setup | Read |
|---|---|
| Set up and run Evelyn | [READMES/README_FIRST.md](READMES/README_FIRST.md) |
| See features, commands, and configuration | [READMES/README.md](READMES/README.md) |
| Understand the modules and data flow | [READMES/ARCHITECTURE.md](READMES/ARCHITECTURE.md) |
| Tune body behavior and animation | [READMES/BEHAVIOR_DIRECTOR.md](READMES/BEHAVIOR_DIRECTOR.md) |
| Review the feature-by-feature build history | [READMES/CHANGELOG.md](READMES/CHANGELOG.md) |
| Contribute, run tests, or check privacy rules | [CONTRIBUTING.md](CONTRIBUTING.md) |

Quick launch on Windows after `setup.bat`:

```powershell
run.bat
```

If something is not working (no voice, no brain, missing model), run the
doctor first:

```powershell
run.bat --doctor
```

It prints an OK/WARN/FAIL table and exits non-zero on a required problem.
`--tts` and `--llm` add real one-shot network checks.

Terminal companion:

```powershell
.\.venv\Scripts\python.exe src\she.py
```

Full test gate:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -q
```
