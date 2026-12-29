# Evelyn

[![CI](https://github.com/larper6767-p/MIMI/actions/workflows/ci.yml/badge.svg)](https://github.com/larper6767-p/MIMI/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-lightgrey)

**A local-first desktop AI companion.** You talk or type, a cloud or local LLM
replies, her voice is synthesized, and a 3D VRM pet reacts live on your
desktop — with mood, gaze, gestures, and lip sync driven straight from the
conversation.

**Model credit:** MIMI2 by BORI, made in VRoid Studio.

---

## What she can do

-  **Voice & typing** — wake word (`hello eve`), interrupt handling, patient turn-taking, and an inline chat bubble (`Ctrl+T`)
-  **LLM conversation** — streaming replies via Gemini (cloud) or Ollama (local), with automatic fallback
-  **Expressive voice** — Fish Audio TTS with mood-aware delivery and non-verbal sound cues
-  **Persistent memory** — durable facts, daily summaries, and an optional local vector store, all inspectable on your machine
-  **3D VRM avatar** — mood-driven expressions, idle movement, cursor gaze, touch reactions, gesture animation, and a clean sprite fallback with no 3D model
-  **Control panel** — every setting in one pastel-themed window, with per-tab reset, undo, and live apply
-  **Body Studio** — a local tool for authoring and testing VRM poses and gesture timelines
-  **A sense of day** — circadian rhythm, agenda, and conversation threads that carry across sessions

> Live2D support was fully removed — VRM is the only 3D renderer, with sprites
> as the sole fallback. See [ADR 0001](docs/adr/0001-renderer-support.md).

---

##  Quick start (Windows)

1. Install **Python 3.11–3.14** from [python.org](https://www.python.org/downloads/) — tick **Add Python to PATH**.
2. Double-click **`setup.bat`** — creates `.venv` and installs the tested dependency versions.
3. Double-click **`run.bat`** — first launch asks for your API keys and writes them to `.env`.

```powershell
# Manual equivalent
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.lock
Copy-Item .env.example .env
.\.venv\Scripts\python.exe src\app.py
```

Something not working? Run the doctor first:

```powershell
run.bat --doctor
```

---

##  Documentation

| Topic | Read |
|---|---|
| Full setup guide | [READMES/README_FIRST.md](READMES/README_FIRST.md) |
| Features, commands, and configuration | [READMES/README.md](READMES/README.md) |
| Modules and data flow | [READMES/ARCHITECTURE.md](READMES/ARCHITECTURE.md) |
| Body behavior and animation | [READMES/BEHAVIOR_DIRECTOR.md](READMES/BEHAVIOR_DIRECTOR.md) |
| Authoring VRM poses in Body Studio | [READMES/BODY_STUDIO.md](READMES/BODY_STUDIO.md) |
| Full build history | [READMES/CHANGELOG.md](READMES/CHANGELOG.md) |
| Contributing, tests, and privacy rules | [CONTRIBUTING.md](CONTRIBUTING.md) |

---

##  Everyday commands

```powershell
# Terminal companion
.\.venv\Scripts\python.exe src\she.py

# Body Studio (pose/timeline editor)
.\.venv\Scripts\python.exe tools\studio.py

# Full test suite
.\.venv\Scripts\python.exe -m pytest tests/ -q
```

The VRM tray menu also has **Open Studio**, **Open Photo Booth**, **View**, and **Control panel**; the control panel's Studio tab can launch both Studio modes, its Avatar tab gathers the View controls, and its Lighting tab exposes VRoid Photo Booth-style key-light horizontal/vertical angle, intensity and color plus ambient, front-fill and rim balance.
