# Foundation Audit

**Branch:** `foundation-audit` from `origin/main` at `905e533`  
**Date:** 2026-12-21  
**Scope:** read-only audit of swallowed errors, background work/shutdown, turn latency, interruption/VAD, memory quality, `src/app.py` coupling, and top risks. No application behaviour was changed. The only repository output is this report. A pre-existing modification to `config/personality.json` was left untouched and unstaged.

> **Historical note (Step 23, 2026-12-29):** the pre-recorded SFX clip system
> (`src/core/sfx.py`, `src/core/sound_splice.py`, and its `core/audio.py`
> hooks) was removed in Step 23. Findings about those files below are kept as a
> dated historical snapshot; their line numbers no longer exist.

## Method and limits at a glance

- Static inspection used Python AST scans over all 76 `.py` files under `src/` plus targeted source reads. Runtime tests used the project venv and real CUDA Whisper, Chroma/MiniLM, the cloud LLM, and Fish Audio where available.
- Runtime state/memory/vector writes were isolated under `%TEMP%`; config trees were read-only, with temporary copies where a test needed edits. `psutil` was installed only into `%TEMP%\audit_pylib`, not into `.venv` or the repository.
- Numbers below are measured unless explicitly labelled source-derived or unverified. Full gaps are in **Not done / couldn't verify**.

---

## 1. Swallowed errors

### Static counts

AST scan of `src/` (76 files):

| Measure | Count |
|---|---:|
| All `except` handlers | 474 |
| Exact `except Exception` handlers | 288 |
| Bare `except:` / `BaseException` handlers | 0 |
| Broad handlers with no warning/error/print/emit/status call in the body | **173** |
| Of those: pure `pass` | 49 |
| Of those: pure `logger.debug(...)` only | 12 |
| Of those: return/continue-only or silent assignment/default | 112 |

The 173 candidates are not all equally harmful: optional-probe and config-default fallbacks are often acceptable. Classification is per handler and depends on what is swallowed:

- **DANGEROUS (5):** silent failure can corrupt/hide memory, privacy, or voice input.
- **FIX (65):** visible feature/continuity/avatar/voice degradation, or failure is only debug-logged.
- **OK (103):** documented optional fallback/default with no normal-path user loss.

Highest-volume silent candidates by file:

| File | Silent candidates | Pure pass | Contains debug |
|---|---:|---:|---:|
| `src/app.py` | 39 | 21 | 2 |
| `src/she.py` | 25 | 3 | 9 |
| `src/core/websearch.py` | 13 | 3 | 0 |
| `src/live2d_face.py` | 13 | 3 | 3 |
| `src/doctor.py` | 11 | 4 | 0 |
| `src/core/audio.py` | 7 | 0 | 3 |
| `src/core/threads.py` | 7 | 4 | 0 |
| `src/vision/screen_capture.py` | 5 | 1 | 0 |
| `src/core/recording.py` | 4 | 0 | 1 |
| `src/core/sfx.py` | 4 | 1 | 1 |
| `src/gui/startup.py` | 4 | 2 | 0 |

All 173 handlers are enumerated in **Appendix A** with location, function, handler body, class, and what is hidden.

### Top 15 swallowed handlers, ranked by user impact

| Rank | Location / handler | Class | What it hides | What the user notices |
|---:|---|---|---|---|
| 1 | `src/she.py:1080` `_extract_facts` | DANGEROUS | Any extraction exception is logged only at DEBUG (`Fact extraction skipped`). | Automatic fact learning silently stops forever; no error. Memory impact. |
| 2 | `src/core/memory.py:294` `relevant_memories` | DANGEROUS | Vector search exception is DEBUG-only and returns `[]`. | Semantic recall silently disappears from the prompt. Memory impact. |
| 3 | `src/memory/vector_store.py:416` `search_memories` | DANGEROUS | Embedding/query exception is DEBUG-only and returns `[]`. | Same loss at the store layer; semantic memory appears empty. Memory impact. |
| 4 | `src/core/recording.py:444` `_record_short` | DANGEROUS | Microphone/capture exception returns `None` with no log. | Voice turns/wake-word samples can be silently dropped; she may say she didn't catch it, or wake word appears dead. Voice impact. |
| 5 | `src/core/memory.py:321` `clear_facts` | DANGEROUS | Vector delete exception is DEBUG-only after clearing the flat facts. | `/forget` can leave embeddings; stale facts can return until a later successful sync/restart. Privacy/memory impact. |
| 6 | `src/she.py:219,237` `_load_today_history` | FIX | Config read failure returns `0` silently; replay failure is DEBUG-only. | Restart continuity silently fails; user starts with amnesia despite today's transcript. Memory impact. |
| 7 | `src/she.py:301,315` `_summarize_session` | FIX | Config failure returns silently; summary exception is DEBUG-only. | Daily summary is never saved/refreshed; recent-history continuity goes stale. Memory impact. |
| 8 | `src/she.py:968` `_extract_threads` | FIX | Extraction exception is DEBUG-only. | Dangling-topic follow-up questions are silently lost. Memory/continuity impact. |
| 9 | `src/app.py:4180` `on_quit` | FIX | Volume/mute state write failure is `pass`. | Volume/mute revert on next launch. |
| 10 | `src/core/threads.py:225` `save` | FIX | Thread-store write failure is `pass`. | Saved follow-up topics disappear on restart. Memory impact. |
| 11 | `src/app.py:527` `_on_tts_failure` | FIX | Voice-issue callback failure is `pass` even though the attempt logs a warning. | If the callback itself fails, the visible "voice unavailable" note may never appear. Voice impact. |
| 12 | `src/live2d_face.py:1013` `_play_expression_for_mood` | FIX | Set-expression failure is DEBUG-only. | Requested mood expression does not appear; face can stay neutral/wrong. Avatar impact. |
| 13 | `src/body_tags.py:264` `load_actions` | FIX | Malformed `body_actions.json` silently falls back to `_DEFAULT_ACTIONS`. | Body actions/tags change or disappear without notice. Avatar impact. |
| 14 | `src/core/audio.py:68` `_unduck` | FIX | Unduck failure is DEBUG-only. | Other apps can remain ducked/quiet after she speaks. Audio impact. |
| 15 | `src/gui/startup.py:83` `ensure_env_keys` | FIX | First-run environment setup failure returns silently. | App starts without required keys; voice/LLM fail later with less actionable errors. Voice impact. |

Other notable swallowed paths include `src/app.py:732` (web search), `src/app.py:766` (self-notes), `src/app.py:772` (threads), `src/core/audio.py:44` (ducking session discovery), `src/live2d_face.py:920` (parameter IDs), `src/motion3_player.py:279,290` (motion parameters), and `src/gui/startup.py:71` (`.env` load).

---

## 2. Background work and shutdown

### Inventory

There are **no `QThread` subclasses, no `asyncio` tasks, no `ThreadPoolExecutor`/`ProcessPoolExecutor`, and no `multiprocessing` use under `src/`**. There is one `QRunnable`/`QThreadPool` job. The complete inventory below covers explicit Python threads, Qt timers, timers from the `keyboard`/`tqdm` libraries observed at runtime, subprocesses, and the Qt WebEngine child.

#### Threads and process-spawning workers

| Owner / object | Start condition | Stop path | Shutdown join/cancel | Can start twice? |
|---|---|---|---|---|
| `Speaker._tts_thread` (`TTS-synth`, **non-daemon**) `src/core/audio.py:277-280` | `Speaker.__init__` during companion init | `Speaker.shutdown()` sets `shutdown_event` (`audio.py:409-416`); loop exits between queue items | `join(timeout=10.0)` each. No cancellation of an in-flight synth attempt; if alive it is logged as warning, but non-daemon thread can keep the process alive until the attempt finishes | No public restart; two `Speaker` instances would create two pairs |
| `Speaker._play_thread` (`TTS-play`, **non-daemon**) `src/core/audio.py:278-280` | Same init | Same `shutdown_event`; exits after current playback/timeout | `join(timeout=10.0)`; `Speaker.stop()` does not stop the thread, only cancels generation/queues (`audio.py:341-347`) | Same |
| `TTS-synth-attempt` (**daemon**, one per synth attempt) `src/core/audio.py:517-520` | Every `_synth_guarded` attempt | No explicit stop; completes, errors, or provider client timeout | Never joined after timeout; abandoned daemon continues and can outlive a turn | Yes: abandoned attempts can overlap; retries are sequential but old timed-out attempts may still run |
| `InterruptMonitor` thread (**daemon**) `src/core/recording.py:283` owned by `PetCompanion` (`app.py:484-487`) | Every `stream_reply` (`app.py:860`) | `_wait_and_stop` calls `monitor.stop()` (`app.py:954`), which sets `_stop` and joins 2 s (`recording.py:286-289`) | Join 2 s; blocked `stream.read` can outlive join. `start()` does not reject a live previous thread and clears `_stop`; old thread can overlap a new one | **Yes**: no live-thread guard; overlapping starts possible |
| `_wait_and_stop` daemon `src/app.py:944-957` | `finally` of every `stream_reply` | Exits after speaker idle or 30 s deadline; calls `speaker.stop()` if trigger is set, then stops/resets monitor | No handle, no join. Shared monitor means an old waiter can stop/reset a later turn's monitor | **Yes**: one per reply; can overlap a new reply/turn |
| `_run_turn` daemon `src/app.py:650-686` | Hotkey, face click, wake word (`start_turn`) | Runs to completion; `turn_lock` prevents concurrent turn work | No handle/join; cannot cancel except stopping speaker | **Yes**: repeated triggers spawn daemon threads that immediately return if lock is held |
| `_run_text_turn` daemon `src/app.py:775-828` | Every accepted typed message | Runs to completion; lock acquired inside thread | No handle/join; cannot cancel a queued thread | **Yes**: repeated sends can spawn extra threads; lock makes extras return |
| `ProactiveTimer._fire` worker daemon `src/gui/runtime.py:65-69` | Proactive timer fires with a message | Runs `companion.say_proactive`; no handle | Never joined; timer resets immediately, so next fire can overlap | **Yes**: timer resets after launch; workers can overlap each other or a turn |
| `WakeWordThread` (`WakeWord`, **daemon**) `src/gui/runtime.py:74-103` | `main()` if `wake_detector` exists (`app.py:3932-3936`) | `stop()` only sets `_stop` (`runtime.py:86-87`) | No join. `wait_for_wake()` blocks in `_oww_loop`/`_whisper_loop` (`recording.py:367-419`) and never checks the stop event, so thread can remain alive after quit (measured) | `start()` has no guard; second call raises `RuntimeError` |
| `keyboard` listener/processing threads (`Thread-3 (listen)`, `Thread-4 (process)`, **daemon**) via `keyboard.add_hotkey` `src/app.py:4086` | First global hotkey registration | `keyboard.unhook_all()` at `app.py:4183` removes hooks | No join/stop of library threads; they remained alive after `app.exec()` returned (measured) | Library singleton; already started by first hotkey |
| `tqdm_monitor` (**daemon**) `tqdm._monitor.py:32` | First tqdm use (observed during model/Whisper work) | Library global monitor; no stop hook in app | No join; remained alive after quit (measured) | Library singleton |
| Natural-language timer `threading.Timer(..., daemon=True)` `src/she.py:748-762` and `src/core/commands.py:140-153` | User asks for a timer | Fires `speaker.say`; no stored handle | No cancel/join; daemon dies only with process | **Yes**: unlimited timers can be created; duplicates not prevented |
| QRunnable `_VrmImportTask` on `QThreadPool.globalInstance()` `src/app.py:191-212,1830-1840` | Loading a VRM file >= 8 MiB with no import in flight | Completes `done`/`failed` signal; no cancel | No explicit wait/cancel at shutdown; global pool owns it | Guarded by `_vrm_import_in_flight`; no double start while in flight |
| `QtWebEngineProcess.exe` child (observed, not created explicitly in source) | VRM/WebEngine page creation | No app-level terminate/close hook | Remained alive immediately after `app.exec()` returned in both runs; tied to parent process lifetime | N/A |

#### Qt timers

All are owned by the Qt event loop/thread that created them; parent destruction is the final backstop. No timer is joined (Qt timers are event-loop callbacks).

| Timer | Where created | Start / stop | Shutdown behaviour | Double-start / notes |
|---|---|---|---|---|
| `ProactiveTimer._timer` (single-shot) | `src/gui/runtime.py:21` | `reset()` start/restart at 28; `stop()` 31; `proactive.stop()` in `on_quit` `app.py:4170` | Explicit stop on quit | `reset()` stops then starts; safe |
| `Pet._turntable_timer` (50 ms) | `src/app.py:1269-1271` | start `set_vrm_turntable` 2079; stop 2081; self-stops if non-VRM 2217 | Not explicitly stopped in `on_quit`; Qt parent destruction | Restarting `.start()` resets interval; one timer |
| `Pet._vrm_view_timer` (16 ms, single-shot) | `src/app.py:1273-1275` | start 2032 only if not active; auto-stop on timeout | Parent destruction | Coalesced by `isActive()` guard |
| `Pet._click_through_timer` | `src/app.py:1285-1287` | start at init 1412 if VRM + supported; **no `.stop()` call in source** | Parent destruction; runs event-loop tick even when click-through disabled (tick gates state) | One timer; disable only resets controller/state (`app.py:2194-2197`) |
| `Pet._save_state_timer` (single-shot) | `src/app.py:1302` | start debounced 2339; auto-stop | `on_quit` calls `save_position` directly (`app.py:4173`); pending timer dies with event loop | Restart resets debounce |
| `Pet._touch_pat_timer` (80 ms) | `src/app.py:1459` | start `_touch_arm` 3419; stop 3071, 3450, 3456, 3465, 3480 | Parent destruction | Restarting resets hold polling |
| `Pet.hide_timer` (single-shot) | `src/app.py:1487` | starts at bubble/end/status handlers; stops on `on_start`, slot input, etc. (e.g. 2515, 2630) | Parent destruction | Restart resets expiry |
| `Pet._input_grace_timer` (single-shot) | `src/app.py:1491-1493` | start 2561; stop 2509, 2516, 2523; `_input_grace_armed` guard | Parent destruction | Guard prevents double-arm |
| `Pet.idle_timer` (single-shot) | `src/app.py:1494` | start 2939 when audio goes idle; stop 2920 while busy; timeout `_go_idle` | Parent destruction | Restart resets idle delay |
| `Pet.tick` (140 ms repeating) | `src/app.py:1495-1496` | starts in `__init__` 1496; **never stopped explicitly** | Parent destruction | One timer; drives audio/circadian/frame polling |
| `Pet._frame_save_timer` (single-shot, lazy) | `src/app.py:3334-3339` | start 3339; auto-stop | Parent destruction | Restart resets 800 ms debounce |
| `QTimer.singleShot` one-shots | `src/app.py:2793,3308,4206` | 1200 ms bubble style restore, 400 ms frame retry, 500 ms greeting | No handles/cancel | Can queue duplicate callbacks if scheduled repeatedly |
| `TypingIndicator._timer` (350 ms) | `src/gui/widgets.py:155` | start `show_indicator` 163; stop `hide_indicator` 166 | Widget parent destruction | Restart resets frame animation |
| `StatusIndicator._pulse_timer` (40 ms) | `src/gui/widgets.py:195` | start non-idle state 210; stop idle 202 | Widget parent destruction | Restart resets pulse |
| `Live2DWidget._timer` (~30 fps) | `src/live2d_face.py:271-273` | starts in `__init__` 273; stops `dispose()` 1256 | `closeEvent` and `on_quit` dispose (`app.py:4188`) | Created once |
| `VrmRenderer._timer` (precise fps) | `src/avatar/vrm_renderer.py:1206-1211` | starts on model load via `_start_timer` 893/1220; stops `dispose()` 2019-2021 | `on_quit` calls `face.dispose()` (`app.py:4186-4190`); stop exception is swallowed | Created lazily once |

#### Subprocesses / external launches

- `src/core/config.py:38`: `subprocess.run(["nvidia-smi", "-L"], timeout=10)` synchronous startup CUDA probe; not background.
- `src/she.py:771` and `src/core/commands.py:167`: fire-and-forget `subprocess.Popen(self.config.apps[name])` for "open <app>"; handle discarded, no terminate/join; can launch unlimited external processes.
- `src/she.py:777` and `src/core/commands.py:181`: `webbrowser.open(...)`; external browser, no handle.
- `src/app.py:3365`: frame editor `subprocess.Popen([sys.executable, tools/live2d_preview.py])`; fire-and-forget, error logged as warning, no terminate/join.
- `QtWebEngineProcess.exe` is a Qt-managed child, not a `subprocess` call in the repo.

### Real shutdown test

Setup: copied config/state/memory to `%TEMP%`, launched the real GUI composition (`Pet` + `PetCompanion`), triggered one text turn so real TTS played, then quit. Two scenarios were measured with `psutil` and `threading.enumerate()`.

| Scenario | Quit duration | Session summary | `Speaker.shutdown` | `VoiceCompanion.shutdown` |
|---|---:|---:|---:|---:|
| Quit 800 ms into first playback | **0.668 s** | 0.045 s | 0.467 s | 0.520 s |
| Quit after playback became idle | **0.929 s** | 0.011 s | 0.452 s | 0.465 s |

Thread/process results were the same in both runs:

- **Before quit:** `MainThread`; non-daemon `TTS-synth` and `TTS-play`; daemon `WakeWord`, `Thread-3 (listen)`, `Thread-4 (process)`, `tqdm_monitor`. `psutil` also saw 162 native threads (CUDA/ONNX/Qt/audio pools) and one child, `QtWebEngineProcess.exe` (PID 20640 in the playback run, PID 11940 in the idle run).
- **Immediately after `app.exec()` returned:** `TTS-synth` and `TTS-play` were gone (normal Speaker join worked). Still alive: daemon `WakeWord`, `Thread-3 (listen)`, `Thread-4 (process)`, `tqdm_monitor` (plus the test harness `audit-watchdog`). The `QtWebEngineProcess.exe` child was still running. `psutil` reported 161 native threads after.
- **Interpretation:** `Thread-3 (listen)` and `Thread-4 (process)` are the `keyboard` library's global listener/processor threads (default Python thread names include the target function name; `keyboard/_generic.py` starts `Thread(target=self.listen)` and `Thread(target=self.process)` as daemons). `keyboard.unhook_all()` at `app.py:4183` removes hotkey hooks but does not stop these threads. `WakeWord` did not join because `WakeWordThread.stop()` only sets an event and `wait_for_wake()` is blocking. `tqdm_monitor` is tqdm's global daemon monitor (`tqdm/_monitor.py:32`). These are daemon/library leftovers; they do not by themselves block process exit, but they are not cleanly shut down.
- **QtWebEngine caveat:** the wrapper called `os._exit(0)` immediately after recording post-exec state to preserve its own process; the child was alive at that measurement point. Normal process exit would terminate the child, but the app has no explicit WebEngine teardown and the child outlives the event loop until the parent dies.
- **Crash-path observation (harness failure):** an earlier wrapper run raised `TypeError` from a bad `QApplication.exec()` call after startup; it left `TTS-synth`/`TTS-play`, `WakeWord`, both keyboard threads, and `QtWebEngineProcess.exe` alive because `on_quit` was never reached. This was a harness call error, not a normal app path, but it confirms there is no `try/finally` lifecycle cleanup around startup/exec.
- **Worst-case shutdown is not measured:** `Speaker.shutdown(timeout=10.0)` joins each non-daemon thread for 10 s (`audio.py:409-416`). `TTS-synth` can be inside `_synth_guarded`, which waits up to `synth_timeout_s` (default 30 s) per attempt with `synth_retries=1` (`audio.py:205-206,508-520`), i.e. up to ~60 s before the loop rechecks `shutdown_event`. Because `TTS-synth` is non-daemon, Python can keep the process alive after the 10 s join timeout until that attempt returns. Real provider responses made both measured quits shorter.

---

## 3. Turn latency

`tools/measure_cadence.py` was inspected; it analyses episode question cadence, not per-stage turn latency. A temporary instrumentation script (`%TEMP%\audit_latency.py`) measured one real turn using a pre-recorded speech WAV, CUDA Whisper `large-v3-turbo` (`float16`), real Chroma MiniLM vector search, real cloud LLM `gpt-oss-120b`, and real Fish Audio TTS. State and memory-store copies were under `%TEMP%`; config was read from the repo read-only, including the pre-existing dirty `config/personality.json` (not modified).

Let `t=0` be the start of `handle_user_input()` (after STT already completed). STT is shown separately relative to its own start.

| Stage | Measured | Relative to turn start |
|---|---:|---:|
| STT (WAV -> text, CUDA Whisper) | 1.419 s | before turn start; total end-of-WAV to first audio ≈ 1.419 + 5.803 = **7.222 s** |
| Memory vector search (cold) | 1.398 s | starts at 0.000, ends ~1.398 s |
| Memory context build (`build_context_block`) | 1.399 s | ends ~1.399 s |
| LLM request start | - | **+1.479 s** |
| LLM first chunk | 0.562 s after request | **+2.041 s** |
| LLM total stream | 0.612 s | ends ~+2.091 s |
| First TTS synthesis start | - | **+2.089 s** |
| First TTS audio ready | 3.670 s first synth duration | **+5.760 s** |
| Playback start | 0.043 s after audio ready | **+5.803 s** |
| `handle_user_input()` returned | - | **+2.105 s** (returns before TTS/playback) |

Interpretation:

- The user hears the first audio at **~5.80 s after the turn handler starts**, or **~7.22 s after the supplied WAV ends**. The function returns at ~2.1 s, so status/reporting latency is not audio latency.
- In this run the biggest contributors were **first TTS synthesis (3.67 s)** and **cold memory retrieval (1.40 s)**; LLM first token was 0.56 s and total LLM 0.61 s.
- Retrieval is not just a cold-start cost: across the five memory conversations, warm `search_memories` calls took **814-969 ms** (`830.10`, `823.96`, `839.91`, `813.99`, `968.61 ms`). `build_context_block` calls it synchronously while assembling the prompt (`src/core/memory.py:417-424`, called from `src/she.py:568-571`).
- Fish Audio logged a warning that `s2.1-pro-free` is not in its SDK's declared model list, but synthesis succeeded in this run. No stage number is missing for this single-turn run; distributions/repeats were not collected.

---

## 4. Interruption and VAD

### How interruption works

**Voice barge-in (GUI only).** `PetCompanion` creates `InterruptMonitor(sample_rate=config.sample_rate, threshold_multiplier=3.5)` at `src/app.py:484-487`; `stream_reply()` starts it for every GUI reply at `app.py:860`. The monitor thread reads 30 ms blocks from a `sounddevice.InputStream`, calibrates 12 samples, and sets `_event` when RMS exceeds `max(noise * 3.5, 0.015)` (`src/core/recording.py:294-315`). The CLI `VoiceCompanion.stream_reply()` (`src/she.py:814`) has no monitor wiring, so voice barge-in is GUI-only.

On trigger:

- Legacy path checks `triggered` only at chunk boundaries and after the grace timestamp (`src/app.py:887-893`); body-control path does the same at `app.py:1046-1052`.
- `self.speaker.stop()` increments the generation, stops pygame, unducks, stops SFX, and drains both TTS queues (`src/core/audio.py:341-347`). Already-synthesising work is not cancelled; its generation is discarded, and an abandoned `TTS-synth-attempt` daemon may continue.
- Legacy path marks `interrupted`, breaks, and may call `_interrupt_yield()` (`app.py:929-933`). Body path calls `_interrupt_yield()` before returning partial text (`app.py:1047-1052`).
- `finally` starts daemon `_wait_and_stop` (`app.py:941-957`) to poll up to 30 s, stop speaker if still triggered, then stop/reset the monitor.

**Typed barge-in.** `start_text_turn()` calls `speaker.stop()` first (`app.py:785`). If `turn_lock` is held, `_cut_in()` trips the monitor and waits up to 4 s for the lock (`app.py:796-816`); timeout returns False and the typed message is dropped with status `(couldn't cut in - try again in a sec)`. This is the one path that explicitly waits and resets. **Hotkey/face `start_turn()`** also calls `speaker.stop()` but only starts a turn if the lock is free (`app.py:650-654`); pressing it mid-turn stops her voice rather than cutting in with a new turn. **Keyboard shush** uses `ctrl+alt+x` by default (`config/interruption.yaml:25`) and `_shush_her` (`app.py:4146` catches failure).

### What happens to turn state when the user speaks over her

- **Partial reply can become history and memory.** Interruption returns the partial text from `stream_reply`; `_respond()` then treats it as a normal reply unless it is empty (`app.py:751-773`). It appends it to `history`, calls `memory.log_turn` for user and assistant, `memory.after_turn()`, harvests self-notes, runs `_extract_facts()`, and `_extract_threads()`. In the legacy path the returned `full` can also include an unspoken trailing buffer because `full` is accumulated before sentence splitting; in the body path it is the joined parsed frames. Only an empty reply pops the user message (`app.py:752-754`).
- **Interrupted attempts are not marked as interrupted downstream.** There is no interrupted flag passed to `_respond`; memory/history cannot tell a partial reply from a complete one.
- **Recovery line can be cancelled immediately.** After `_interrupt_yield()` queues a recovery line, `_wait_and_stop()` tests `speaker.is_playing()` first, then `interrupt_monitor.triggered`; the trigger is still set at that point, so it can call `speaker.stop()` and cut off the recovery speech before `monitor.reset()`. This is a source-path finding; it was not reproduced with live speech in the shutdown test.
- **Cross-turn monitor race.** `_wait_and_stop` is per-reply and not tied to a turn generation. It stops/resets the shared `InterruptMonitor` after polling; if the next turn starts while the old waiter is alive (e.g. during queued/overlapping speech), the old waiter can stop the new turn's speech or reset the new turn's monitor. `InterruptMonitor.start()` also has no live-thread guard and clears `_stop`, so overlapping starts can leave an old monitor thread reading alongside a new one.
- **Stream stall.** While the LLM stream is stalled after TTS has started, the chunk-boundary check cannot run and `_wait_and_stop` does not start until `stream_reply` returns, so voice barge-in waits for the next chunk/end.
- **TTS queue cancellation.** `Speaker.stop()` drains queued sentences/audio and increments generation; playback checks `gen != self.gen` (`audio.py:572-580`) and stops. Synth attempts already running are not cancelled.

### Microphone/VAD settings

| Setting | Where | Current value/behaviour |
|---|---|---|
| `listening.enabled` | `config/listening.yaml:17` | `true` (patient endpointing + backchannels) |
| `end_silence_s` | `config/listening.yaml:20` | `1.6` s |
| `max_grace_s`, `min_words_grace_s`, `min_words` | `config/listening.yaml:21-23` | `3.0`, `1.5`, `2` |
| `tail_window_s` | `config/listening.yaml:24` | `12.0` s |
| `open_words` | `config/listening.yaml:28-55` | editable list |
| `backchannels`, timing, `mute_s`, lines | `config/listening.yaml:59-86` | `true`; 0.9-1.4 s window, min 6 s speech, 9 s gap, 0.7 s mute, editable lines |
| `post_grace_s` | `config/listening.yaml:74` | `3.0` s |
| Interruption/recovery behavior | `config/interruption.yaml` | enabled; 3 recovery lines; min 24 chars; 20 s gap; max streak 2; stale 600 s; yield mood `curious`; hotkey `ctrl+alt+x` |
| `interruption.enabled`, `hotkey` | `config/interruption.yaml:14,25` | `true`, `ctrl+alt+x` |
| `sample_rate` | `src/core/config.py:323` | 16 kHz |
| `vad_threshold_multiplier` | `src/core/config.py:353`, passed at `src/she.py:403,484` | default 3.0, but **ignored** by `record_until_silence`; `Config` does not load it from YAML |
| `min_audio_length` | `src/core/config.py:354` | 0.5 s |
| `max_record_seconds` | `src/she.py:62`, `/t` command | 20 s start; CLI runtime `/t` can change it |

**Not configurable / hardcoded:**

- `calibrate_noise()` uses 15 samples, multiplier `3.0`, floor `0.01` (`src/core/recording.py:27-33`). `record_until_silence` accepts `threshold_multiplier` but calls `calibrate_noise(stream, block)` without passing it (`recording.py:64,129`). `_record_short` uses 5 samples but the same hardcoded multiplier/floor (`recording.py:431`).
- `InterruptMonitor` threshold multiplier `3.5`, noise floor `0.015`, 12 noise samples, and 30 ms blocks are hardcoded (`recording.py:295-308`); `app.py:484-487` passes 3.5 explicitly. There is no UI or YAML setting for barge-in sensitivity.
- Other hardcoded values: 30 ms block (`block = int(sample_rate * 0.03)`), `preroll_s=0.24`, `wait_seconds=8.0`, default `silence_seconds=2.0` when listening is off, `max_seconds=20.0`, default extreme silence `40.0` plain (`end_s + grace + 2.0` in listening mode, `she.py:486`), 0.5 s monitor grace (`app.py:861,917,991`), 30 s waiter cap, and 2 s monitor join. There is no setting for per-turn mic sensitivity, false-interrupt tolerance, or live barge-in threshold.

---

## 5. Memory quality

### Method

Real `ModelInterface` (cloud LLM `gpt-oss-120b`, temperature 0.1), real Chroma persistent store, real ONNX all-MiniLM-L6-v2 embeddings, `top_k=4`, `max_distance=2.0`, one isolated collection per conversation. For each scripted turn, the script ran the real `build_extraction_prompt(..., structured=True)` and `extract_and_validate(..., enable_semantic_dedupe=True)` and then `MemoryManager.add_fact` / `VectorStore.search_memories`. It invoked extraction after **every** turn to isolate dedupe/retrieval; production's every-other-turn cadence was therefore bypassed in this test and is assessed separately below. Full raw results are in `%TEMP%\audit_memory_results.json`.

### Five conversations

| Conversation | Stored after turns | Merged/rejected | Retrieval (query) | Wrongly kept |
|---|---|---|---|---|
| 1. Location: "I live in Delhi." then "I moved to Mumbai last month." | Both: `The user lives in Delhi`; `The user moved to Mumbai last month` | None; similarity only 0.5865 | `Where does the user live?` -> **Delhi 0.5812 first**, Mumbai 0.4663 second; both in context block | **`The user lives in Delhi`** |
| 2. Duplicate: "I love dark chocolate." then "I really love dark chocolate a lot." | One: `The user loves dark chocolate` | Second normalized to same text; exact duplicate rejected | Chocolate query -> `The user loves dark chocolate` 0.7829 | None |
| 3. Allergy: "I'm allergic to peanuts." then "I'm no longer allergic to peanuts." | Only `The user is allergic to peanuts` | Correction **rejected** as `semantic_duplicate:The user is allergic to peanuts:0.951` | Allergy query -> old `The user is allergic to peanuts` 0.9179 | **`The user is allergic to peanuts`** |
| 4. Job: "I work as a nurse at City Hospital." then "I just started a new job as a teacher." | Both: nurse-at-City-Hospital and started-new-job-teacher | None; similarity 0.4225 to nurse | Work query -> **nurse 0.5076 first**, teacher 0.4825 second; both in context block | **`The user works as a nurse at City Hospital`** |
| 5. Profile: name Asha + lives in Pune; favorite drink masala chai | All three facts | None | Combined query -> chai 0.4973, Pune 0.1222, **Asha 0.0666 last**; all three in context block | None, but ranking is poor (name is least similar yet kept) |

Warm `search_memories` latency in these runs: 830.10, 823.96, 839.91, 813.99, and 968.61 ms. The permissive `max_distance: 2.0` (`config/memory.yaml:44`) also lets weak hits through: Pune distance 1.7557 and Asha distance 1.8668 (cosine 0.1222/0.0666) were returned.

### Direct semantic-dedupe matrix

Threshold is fixed at cosine `0.92` (`src/core/fact_extraction.py:199`). Same store/embedder.

| Pair (old -> new) | Cosine | Decision | Expected? |
|---|---:|---|---|
| `loves dark chocolate` -> `really loves dark chocolate` | 0.9828 | merged / rejected new | Good |
| `allergic to peanuts` -> `has a peanut allergy` | 0.8983 | kept both | **Missed duplicate** (below threshold) |
| `works as a nurse at City Hospital` -> `employed as a nurse at City Hospital` | 0.9471 | merged / rejected new | Good |
| `lives in Delhi` -> `lives in Mumbai` | 0.7458 | kept both | **Stale value not superseded** |
| `is allergic to peanuts` -> `is no longer allergic to peanuts` | 0.9510 | **merged / rejected new** | **Wrong: correction deleted** |
| `works as a nurse` -> `works as a teacher` | 0.4858 | kept both | **Stale value not superseded** |

Root causes in code:

- `semantic_dedupe()` only compares embedding similarity against a single 0.92 threshold and rejects the new fact as a duplicate (`src/core/fact_extraction.py:195-256`). It has no polarity/negation detector and no notion of "update/supersede"; a correction with similar wording (allergy/no longer allergic) is treated as a duplicate, while a genuine slot update with different wording (Delhi/Mumbai, nurse/teacher) is kept alongside the stale value.
- `MemoryManager` has append-only `_facts` and no replace/retire path (`src/core/memory.py:301-322`); `build_context_block` injects all flat facts (newest cap only) plus relevant vector hits (`memory.py:388-424`). Stale facts therefore reach the prompt directly, even when the vector ranking order happens to put a newer fact second.
- Production extraction cadence is separate from the test: `_FACT_SCAN_EVERY = 2` (`src/she.py:194`), `_turns_since_fact_scan` is incremented and returns unless it reaches 2 (`she.py:1029-1034`), and the prompt only receives the current `(user_text, reply_text)` (`she.py:1043`). A fact stated on a skipped turn is never revisited unless the user repeats it. This is source-derived, not exercised by the every-turn conversation script.
- `clear_facts()` clears flat facts before attempting vector deletion and swallows vector failure at DEBUG (`src/core/memory.py:314-322`), which can leave stale embeddings until a later successful `sync_vector_store` or restart.

---

## 6. `src/app.py` size and coupling

`src/app.py` is **4,222 lines**. AST structure:

| Region | Lines | Approx. lines | Responsibility |
|---|---:|---:|---|
| Module header / optional imports / config & CLI globals | 1-185 | 185 | env/root/path setup, optional dependency probes, renderer availability, config loaders |
| VRM import worker | 186-212 | 27 | `_VrmImportSignals`, `_VrmImportTask(QRunnable)` |
| Module helpers | 214-438 | 225 | Qt format setup, args, config/YAML loaders, body-action resolution, initial size |
| Module tail before classes | 439-475 | 37 | remaining module-level setup/helpers |
| `PetCompanion` | 476-1235 | **760** | prompt/system message, voice/text turn orchestration, `_cut_in`, `stream_reply`, body streaming, interruption yield, proactive generation, TTS/GUI bus bridge |
| `Pet` | 1238-3869 | **2,632** | Qt widget, layout/geometry, VRM/Live2D lifecycle, import/view/click-through, bubble/slot/input, signals/status, frame editor, touch reactions, context menu/reload/stats |
| `main()` | 3878-4218 | **341** | CLI/Qt app, tray, hotkeys, bus wiring, wake thread, proactive timer, greeting, shutdown hook |

Sub-clusters inside `Pet` (approximate, method boundaries; some init lines interleave state for these clusters):

- VRM model/import/view/click-through: `1745-2223` + init `1257-1310` (~580 lines)
- Window construction/layout/geometry: `1239-1514`, `1519-1741`, `2276-2354` (~950 lines)
- Bubble/slot/input/status/signal handlers: `2358-2836` + init `1289-1320, 1455-1497` (~560 lines)
- Frame model/editor: `3263-3367` (~105 lines)
- Mouse/geometry/orbit/resize events: `2948-3259` (~312 lines)
- Touch reactions: `3371-3630` (~260 lines)
- Context menu/reload/stats: `3634-3869` (~236 lines)

### Proposed split order, safest first (not performed)

1. **Pure helpers + VRM import worker** (`1-475`, especially `186-212`, `251-438`) -> `gui/app_helpers.py` and `gui/vrm_import.py`. No widget lifecycle or bus state; easiest to move with unchanged behaviour and import-level tests.
2. **Touch reactions** (`3371-3630`) -> `gui/touch_controller.py` mixin/controller. Feature-flag gated, self-contained classifier/gate/timer logic; keep callback plumbing in `Pet`.
3. **Frame model/editor** (`3263-3367` plus frame menu entry points) -> `gui/frame_controller.py`. Mostly file/config persistence and preview launch; isolate from mouse/layout code.
4. **Context menu, reload, stats** (`3634-3869`) -> `gui/menus.py`. Depends on many `Pet` attributes, so do after touch/frame helpers are extracted; mechanical otherwise.
5. **`main()` composition root** (`3878-4218`) -> `gui/bootstrap.py` with `app.py`'s `main()` delegating. Broad wiring is mechanical, but startup/shutdown ordering is critical; add a smoke harness for quit paths before moving.
6. **`PetCompanion`** (`476-1235`) -> `gui/companion.py`. Cohesive turn controller; must move/encapsulate module globals (`_BODY_CONTROL`, `_FACE_RENDERER`, config refs) and keep `VoiceCompanion` compatibility. Medium risk because interruption/shutdown live here.
7. **Bubble/slot/input/status handlers** (`2358-2836`) -> `gui/bubble_controller.py` (or mixin). Medium-high risk due Qt signals, timers, `_companion_ref`, and hover/visibility state.
8. **VRM controller** (`1745-2223` + init VRM state) -> `gui/vrm_controller.py`. High risk: WebChannel/QWebEngine, `QThreadPool`, click-through native window state, model load callbacks.
9. **Window layout/geometry/mouse events** (`1519-1741`, `2276-2354`, `2948-3259`) -> `gui/pet_window.py` / `gui/geometry.py`. Highest risk: orbit/pan/resize/click-through/hover/touch event paths share coordinate state; move last.
10. **Leave `Pet` as a thin Qt composition shell** and remove remaining module-level mutable globals from `app.py`. Verify import boundaries and startup/shutdown after each step.

Safest-first ordering rationale: extraction steps 1-4 have small call surfaces and no thread creation; step 5 is mechanical but touches process lifecycle; steps 6-9 peel apart the stateful controller/widget core, with VRM and mouse/geometry last because they have the most cross-coupling and were the source of most `app.py` swallowed handlers/timers.

---

## 7. Top 10 ranked risks

Severity: **High** = silent data/privacy/voice failure or broken core memory; **Medium** = visible degradation/leak/continuity loss. Effort: **S** <1 day, **M** 1-3 days, **L** >3 days.

| Rank | Risk | Severity | Effort | Evidence | Exact proposed fix |
|---:|---|---|---|---|---|
| 1 | **Memory corrections/updates are mishandled.** Allergy correction is rejected as duplicate; Delhi/Mumbai and nurse/teacher both persist. | High | M | `src/core/fact_extraction.py:195-256`; measured conv1/3/4 and dedupe matrix; `src/core/memory.py:307-312,388-424` | Add slot-aware reconciliation before semantic dedupe: classify fact `(subject, predicate, value)`; detect negation/update markers (`no longer`, `not`, `moved`, `started`, `now`); on update, replace/retire old fact in `_facts` and delete/update its vector ID; never reject a correction as `semantic_duplicate` solely on cosine >=0.92. Add tests for allergy correction, location, job, and true paraphrase (peanut allergy) pairs. |
| 2 | **Fact extraction skips every other turn and only sees the current pair.** Facts stated on skipped turns are never learned. | High | S/M | `src/she.py:194,1029-1043`; production cadence bypassed in conv test | Remove the `_FACT_SCAN_EVERY` gate or maintain a pending buffer of unscanned user/assistant pairs and process it on the next scan; include pending turns in the extraction prompt; run extraction for every turn asynchronously or batch every N without dropping turns; add a test where a fact appears only on turn 1. |
| 3 | **Memory failures are silent, including `/forget` vector deletion failure.** | High | S/M | `src/she.py:1080-1081`; `src/core/memory.py:294-296,314-322`; `src/memory/vector_store.py:416-418` | Promote extraction/search/clear failures to warning/error with turn context; expose a visible health/status when vector memory is disabled or failing; make `clear_facts` return success/failure, retry deletion, and report `/forget` failure to the user; fail closed/avoid injecting stale vectors if clear fails; add startup self-check and tests. |
| 4 | **Memory retrieval is on the blocking turn path (~0.8-1.0 s warm, 1.4 s cold).** | High | M | Measured latency + 5 memory runs; `src/core/memory.py:417-424`; `src/she.py:568-571`; `config/memory.yaml:40-44` | Prewarm store/embedder on startup; cache query embeddings and recent retrievals; move semantic search off the prompt-assembly critical path (start during STT/recording or run speculative search and await before LLM); consider a faster embedding backend or lower-cost retrieval for short-term turns; tune `max_distance` and top-k; measure p50/p95 before/after. |
| 5 | **Mic sensitivity is effectively dead and VAD thresholds are hardcoded; judge failure degrades to extreme silence.** | High | S/M | `src/core/recording.py:27-33,64,129,197,295-308`; `src/she.py:403,484`; `src/app.py:484-487`; `config/listening.yaml` | Thread `threshold_multiplier` into `calibrate_noise(..., threshold_multiplier=...)`; load/validate `vad_threshold_multiplier` in `Config`; make `InterruptMonitor` multiplier/floor/noise-sample settings configurable; surface sensitivity in config/UI; on judge/partial failure use a bounded fallback instead of waiting to extreme silence; add VAD tests with synthetic noise/speech levels. |
| 6 | **Interrupt monitor lifecycle races and cross-turn cancellation.** `start()` can overlap old monitor; old `_wait_and_stop` can stop/reset a new turn; recovery line may be stopped immediately. | High | M | `src/core/recording.py:280-292`; `src/app.py:860,944-957,1046-1052,1102-1119` | Give every turn a generation/token and pass it to monitor and `_wait_and_stop`; never start a monitor while a previous one is alive (stop/join or reuse one owned monitor); make `_wait_and_stop` exit if token differs; clear trigger before queueing recovery speech; stop monitor from one turn finalizer, not per-callback daemons; add an overlap test (turn N+1 starts while N's waiter is alive). |
| 7 | **Interrupted partial (and sometimes unspoken) replies are logged to history/memory.** | High | M | `src/app.py:751-773,929-933,1046-1052`; legacy `full` includes buffered text | Return an explicit result object `(spoken_text, mood, interrupted, generation)` from `stream_reply`; pass `interrupted` to `_respond`; append only confirmed/spoken text and skip memory/fact/thread extraction or mark partial turns; pop user history only when nothing was spoken; test barge-in during first sentence, mid-sentence, and trailing buffer. |
| 8 | **Shutdown leaves threads/child alive and can block on non-daemon TTS.** WakeWord/keyboard/tqdm survive event loop; QtWebEngine child remains; stalled synth can outlive 10 s joins. | High/Medium | M | Measured shutdown runs; `src/core/audio.py:277-280,409-416,517-520`; `src/gui/runtime.py:74-103`; `src/app.py:4169-4193`; observed `QtWebEngineProcess.exe` | Add a total shutdown deadline and cancellation channel into `_synth_guarded`; stop retries when `shutdown_event` is set; do not leave non-daemon TTS threads able to block process exit (or join with bounded retry and make threads daemon-safe); make `WakeWordDetector.wait_for_wake` check a stop event/close stream; explicitly close WebEngine page/view before quit; add join/stop for keyboard hook lifetime or document library daemon threads; wrap startup/exec in `try/finally` cleanup. |
| 9 | **Continuity/persistence failures are swallowed.** Restart history, daily summary, thread store, quit state, self-notes/web search. | Medium | S | Appendix A: `src/she.py:219-238,301-316,911-912,968-969,1017-1018`; `src/core/threads.py:187-188,225-226`; `src/app.py:4180-4181,766-767,732-733` | Log warnings/errors with context; return success/error from save/load helpers; write state/threads atomically; surface a one-time status on failed persistence; queue/retry daily summary; validate/back up corrupt stores before treating as empty; add failure-injection tests. |
| 10 | **`src/app.py` is a 4,222-line monolith coupling startup, turn logic, UI, VRM, timers, and shutdown.** | Medium | L | Section 6 line counts; `src/app.py` structure | Execute the split order in Section 6, starting with pure helpers/VRM import worker and touch/frame/menu extraction; add smoke tests for app import, quit during/after playback, and turn interruption after each extraction; leave `Pet` as a thin composition shell. |

Avatar silent-degradation handlers (Live2D expression/parameter/motion writes, body-action defaults, VRM dispose) are below the top 10 because they are visual rather than memory/voice/privacy, but they are real and are listed in Appendix A.

---

## 8. Not done / couldn't verify

- **No physical microphone/speaker barge-in test.** Real voice-over-her interruption (speaking while she plays, timing of `InterruptMonitor` trigger, recovery line cutoff, cross-turn race) was assessed from source only; the shutdown test played real TTS and quit, but did not simulate a live user shouting over her. The recovery-line immediate-cancel and monitor-race paths were not reproduced.
- **No live UI barge-in with the GUI at a real 5+ turn conversation.** Memory tests ran the real extraction/vector pipeline directly against scripted text, not through the GUI/audio loop, and invoked extraction on every turn, so production `_FACT_SCAN_EVERY=2` cadence was not exercised end-to-end.
- **Latency is one sample.** One WAV, one configuration, one LLM/TTS provider; no repeat distribution, no p50/p95, no live microphone latency, no stalled-network TTS measurement. End-of-WAV to first audio (~7.22 s) is derived by adding separately started STT time and turn time, not a single continuous wall-clock run.
- **Worst-case TTS shutdown was not reproduced.** The ~60 s potential non-daemon TTS-block estimate comes from `synth_timeout_s=30 s` x 2 attempts and `join(timeout=10)`; real provider responses were fast. No test forced a hung Fish Audio request.
- **Post-exec leftover inspection has a harness caveat.** The shutdown wrapper intercepted `app.exec()` and called `os._exit(0)` after recording state; `QtWebEngineProcess.exe` was alive at that moment. Whether explicitly destroying/closeEvent on the QWebEngine view exits the child earlier was not tested. Daemon/library leftovers (`WakeWord`, keyboard threads, `tqdm_monitor`) die when the parent process exits; "leftover" here means alive after the event loop before process exit.
- **Thread attribution is name/source-based.** `Thread-3 (listen)`/`Thread-4 (process)` matched Python's default target-name format and `keyboard/_generic.py` target names; no runtime stack dump was captured. `tqdm_monitor` matched tqdm's monitor thread; which import first triggered tqdm was not isolated. `psutil` saw many native threads (CUDA/ONNX/Qt/audio) that `threading.enumerate()` does not expose.
- **No full test suite or regression run.** The audit made no code changes, so no pytest suite was run; only targeted static scans and the temporary runtime scripts above were executed.
- **No runtime exercise of every one of the 173 swallowed handlers.** Classification is source-based; some `OK` config fallbacks may become visible only with malformed YAML/JSON, and some `FIX` paths may be rarely reachable.
- **No `app.py` split performed.** Section 6 is a proposal only, as required.
- **Tooling isolation caveat:** `psutil` lives only in `%TEMP%\audit_pylib`; temporary scripts/results live under `%TEMP%`. Pre-existing dirty `config/personality.json` was neither modified nor staged.

---

## Appendix A - All 173 silent/broad handlers

Every broad `except Exception` handler under `src/` whose body has no warning/error/print/emit/status call is listed below. `DANGEROUS` = silent failure can corrupt/hide memory, privacy, or voice input; `FIX` = visible feature/voice/avatar/continuity degradation; `OK` = intentional optional/default fallback. Counts: **5 DANGEROUS, 65 FIX, 103 OK**.

### DANGEROUS (5)

- **src/core/memory.py:294** `relevant_memories` - `logger.debug(f'Vector search skipped: {e}') \| return []` - DEBUG-only failure returns []; prompt loses all semantic recall. Memory impact.
- **src/core/memory.py:321** `clear_facts` - `logger.debug('Vector fact clear skipped: %s', e)` - DEBUG-only vector delete failure; /forget can leave embeddings that later resurrect stale facts. Privacy/memory impact.
- **src/core/recording.py:444** `_record_short` - `return None` - Short-capture failure returns None with no log; the voice turn/wake-word sample is silently dropped. Voice impact.
- **src/memory/vector_store.py:416** `search_memories` - `logger.debug('Vector search failed: %s', e) \| return []` - DEBUG-only search failure returns []; semantic recall silently disappears. Memory impact.
- **src/she.py:1080** `_extract_facts` - `logger.debug(f'Fact extraction skipped: {e}')` - DEBUG-only fact extraction failure; automatic memory can silently stop forever. Memory impact.

### FIX (65)

- **src/app.py:3950** `main` - `logging.getLogger(__name__).debug('voice setup notice skipped: %s', e)` - Voice-setup notice failure is DEBUG-only; if voice is misconfigured the user may miss the hint explaining silent TTS. Voice impact.
- **src/app.py:527** `_on_tts_failure` - `pass` - Voice-issue callback failure hidden; user may not learn TTS is unavailable. Voice impact.
- **src/app.py:624** `system_message` - `pass` - Question-guard prompt block silently disappears; question cadence changes.
- **src/app.py:732** `_respond` - `logger.debug(f'[websearch] skip: {e}') \| web_block = None` - GUI web-search failure is DEBUG-only; answer has no fresh context and no visible notice.
- **src/app.py:766** `_respond` - `logger.debug(f'[self-notes] harvest skipped: {e}')` - Self-written memory note is lost silently. Memory impact.
- **src/app.py:772** `_respond` - `pass` - Dangling-topic extraction swallowed; promised follow-ups never arrive. Memory/continuity impact.
- **src/app.py:804** `_cut_in` - `pass` - Typed cut-in trip failure hidden; typed barge-in can fail without explanation.
- **src/app.py:814** `_cut_in` - `pass` - Interrupt-monitor reset failure hidden; next turn can start with a tripped monitor.
- **src/app.py:1118** `_interrupt_yield` - `pass` - Recovery line / yield mood failure silent; user hears a dead stop instead of recovery. Voice impact.
- **src/app.py:1930** `_on_vrm_model_loaded` - `pass` - VRM idle-art reset failure hidden after model load. Avatar impact.
- **src/app.py:3598** `_fire_touch_action_keys` - `available = set()` - Touch action-key lookup failure hidden; body actions silently omitted. Avatar impact.
- **src/app.py:4180** `on_quit` - `pass` - Volume/mute state write failure hidden; settings revert next launch.
- **src/app.py:565** `_current_renderer_caps` - `caps = None` - Renderer capability lookup failure hidden; body-tag filtering may be wrong. Avatar impact.
- **src/app.py:592** `system_message` - `pass` - Circadian prompt block silently absent; time-of-day behaviour disappears.
- **src/app.py:603** `system_message` - `pass` - Agenda prompt block silently absent; her agenda context disappears.
- **src/app.py:2914** `_on_tick` - `pass` - Periodic circadian tick failure hidden; background state stops updating.
- **src/app.py:4146** `_shush_her` - `pass` - Keyboard shush failure hidden; hotkey silently does nothing.
- **src/app.py:4189** `on_quit` - `pass` - Live2D/VRM dispose failure hidden; GL resources/timers may linger at shutdown. Avatar/cleanup impact.
- **src/avatar/factory.py:67** `configure_opengl_format` - `logger.debug('OpenGL format not configured: %s', exc) \| return` - OpenGL format failure DEBUG-only; transparency/alpha can fail. Avatar impact.
- **src/avatar/vrm_renderer.py:2022** `dispose` - `pass` - VRM timer stop failure hidden; animation timer may outlive dispose. Avatar/cleanup impact.
- **src/behavior_state.py:117** `load_config` - `return DEFAULTS` - Malformed behavior config silently uses defaults; personality/state behaviour changes.
- **src/body_tags.py:264** `load_actions` - `data = _DEFAULT_ACTIONS` - Malformed body_actions.json silently falls back to defaults; avatar actions/tags change without notice. Avatar impact.
- **src/core/audio.py:44** `_get_system_sessions` - `return []` - Audio-session enumeration failure means ducking silently never works.
- **src/core/audio.py:56** `_duck` - `logger.debug(f'Duck failed: {e}')` - Ducking failure DEBUG-only; system audio not lowered.
- **src/core/audio.py:68** `_unduck` - `logger.debug(f'Unduck failed: {e}')` - Unduck failure DEBUG-only; other apps can stay quiet.
- **src/core/config.py:62** `_body_action_moods` - `return _fallback` - Body-action mood derivation failure uses fallback moods; body prompt may be incomplete. Avatar impact.
- **src/core/recording.py:197** `record_until_silence` - `logger.debug(f'pause_judge failed: {judge_err}') \| res = {'dispatch': False}` - pause_judge failure DEBUG-only; endpointing falls back to extreme silence and turns feel slow.
- **src/core/sfx.py:347** `_start` - `logger.debug('[sfx] cannot play %s: %s', clip, e) \| return False` - SFX playback failure DEBUG-only; the sound cue is silently missing. Audio/avatar impact.
- **src/core/threads.py:187** `load` - `return` - Corrupt thread store is treated as empty; dangling topics vanish.
- **src/core/threads.py:225** `save` - `pass` - Thread-store save failure silent; follow-ups are lost on restart.
- **src/core/turn_taking.py:218** `tail_seconds` - `return np.zeros(0, dtype=np.float32)` - tail_seconds failure returns empty audio; endpoint judge cannot hear the tail.
- **src/core/websearch.py:187** `_default_fetch` - `return []` - Default fetch/import failure returns []; web lookup silently unavailable.
- **src/core/websearch.py:207** `_default_fetch` - `return []` - Default fetch failure returns []; web lookup silently unavailable.
- **src/core/websearch.py:236** `perform` - `raw = []` - Search normalization failure returns []; no fresh context.
- **src/gui/startup.py:71** `load_env` - `pass` - .env load failure is silent; missing API keys surface later as failures.
- **src/gui/startup.py:83** `ensure_env_keys` - `return` - First-run env setup failure returns silently; app starts without required keys.
- **src/live2d_face.py:697** `canvas_units` - `return None` - Canvas-unit query failure hidden; hit testing/drag geometry may be disabled.
- **src/live2d_face.py:709** `px_per_unit` - `return None` - Pixel-per-unit query failure hidden; drag/hit geometry may be disabled.
- **src/live2d_face.py:920** `_model_param_ids` - `logger.debug('Could not read live2d parameter IDs: %s', e) \| return set()` - Parameter-ID read failure hidden; body-control/param animations can stop. Avatar impact.
- **src/live2d_face.py:393** `_resolve_expression_params` - `lo = hi = default = None` - Expression-parameter resolution failure hidden; mood expression may not play. Avatar impact.
- **src/live2d_face.py:1013** `_play_expression_for_mood` - `logger.debug(f'SetExpression({exp_key}) failed: {e}') \| self._active_expression = None` - Expression set failure DEBUG-only; requested mood expression does not appear. Avatar impact.
- **src/live2d_face.py:1020** `_play_expression_for_mood` - `logger.debug(f'ResetExpression failed: {e}')` - Expression reset failure DEBUG-only; face can stay in wrong expression. Avatar impact.
- **src/live2d_face.py:1361** `_apply_drag_physics` - `pass` - Drag-physics apply failure hidden; body motion/physics silently stops. Avatar impact.
- **src/live2d_face.py:1401** `_flush_params` - `pass` - Parameter flush failure hidden; animation frame may be incomplete. Avatar impact.
- **src/live2d_face.py:1434** `_flush_params_direct` - `pass` - Direct parameter flush failure hidden; animation frame may be incomplete. Avatar impact.
- **src/live2d_face.py:1214** `paintGL` - `rb_breath = rb_anglez = float('nan')` - Paint fallback sets NaNs silently; a frame can glitch without a log. Avatar impact.
- **src/memory/vector_store.py:297** `count` - `return 0` - Count failure reports 0; a broken store looks empty and search is skipped.
- **src/motion3_player.py:279** `_write_params` - `self._known_params = set()` - Parameter discovery failure resets known params; motion may not animate. Avatar impact.
- **src/motion3_player.py:290** `_write_params` - `pass` - Parameter write failure hidden; motion frame silently skipped. Avatar impact.
- **src/she.py:167** `__init__` - `_vision_model = ''` - Vision config import failure silently disables screen vision.
- **src/she.py:219** `_load_today_history` - `return 0` - Same-day restart history config read fails silently and returns 0; user gets amnesia after restart. Memory impact.
- **src/she.py:237** `_load_today_history` - `logger.debug(f'Restart continuity skipped: {e}') \| return 0` - Restart replay failure is DEBUG-only; user gets amnesia after restart. Memory impact.
- **src/she.py:301** `_summarize_session` - `return` - Daily summary skip is silent; continuity block never updates. Memory impact.
- **src/she.py:315** `_summarize_session` - `logger.debug('Session summary skipped: %s', e)` - Session summary failure hidden; daily summary not saved. Memory impact.
- **src/she.py:364** `apply_config` - `logger.debug('apply_config: relationship tiers not updated: %s', e)` - Relationship-tier reload failure hidden; closeness behaviour stale.
- **src/she.py:424** `_record_voice` - `return self._record_plain()` - Listening YAML import failure silently falls back to fixed capture; patient endpointing lost.
- **src/she.py:622** `system_message` - `logger.debug('[aliveness] prompt layer unavailable: %s', e)` - Aliveness prompt layer failure hidden; persona/aliveness context disappears.
- **src/she.py:968** `_extract_threads` - `logger.debug(f'[threads] extraction skipped: {e}')` - Dangling-topic extraction failure hidden; follow-up questions lost.
- **src/she.py:1017** `_web_context` - `logger.debug(f'[websearch] skipped: {e}') \| return None` - Web-search failure DEBUG-only; no fresh context and no user notice.
- **src/she.py:440** `judge` - `partial = ''` - Partial-transcript failure makes endpoint judge blind; turns may wait for extreme silence.
- **src/she.py:535** `system_message` - `pass` - Long-mode suffix failure hidden; /long has no effect.
- **src/she.py:808** `_verb_command` - `pass` - Command acknowledgement speech failure hidden.
- **src/she.py:911** `handle_user_input` - `logger.debug(f'[self-notes] harvest skipped: {e}')` - Self-note harvest failure hidden; memories she tried to save are lost.
- **src/she.py:455** `judge` - `line = None` - Backchannel chooser failure hidden; listening noises silently stop.
- **src/she.py:466** `judge` - `pass` - Backchannel playback failure hidden; no user notice.

### OK (103)

- **src/app.py:356** `_closeness_baseline` - `return 0.0` - Relationship baseline falls back to 0.0; only visible if state file is corrupt.
- **src/app.py:436** `_resolve_initial_size` - `pass` - Initial window size falls back to configured default.
- **src/app.py:544** `_state_line` - `return None` - Optional live-state prompt line omitted.
- **src/app.py:745** `_respond` - `self._finalize_prompt_report() \| self.history.pop() \| return` - Stream failure already logged/spoken by stream_reply; history is cleaned up.
- **src/app.py:1148** `_thread_followup` - `return ''` - No thread follow-up; proactive falls back to agenda/pool.
- **src/app.py:1163** `_agenda_excuse` - `return ''` - No agenda excuse; proactive falls back to pool.
- **src/app.py:2009** `_load_vrm_view` - `pass` - Saved VRM view falls back to default; cosmetic only.
- **src/app.py:2233** `_load_idle_override` - `return default` - Persisted idle override unreadable; configured default used.
- **src/app.py:2250** `_load_liveliness_override` - `return default` - Persisted liveliness override unreadable; configured default used.
- **src/app.py:2259** `_load_behavior_director_override` - `return default` - Persisted behavior-director override unreadable; default used.
- **src/app.py:2306** `restore_position` - `pass` - Window position restore falls back to screen default.
- **src/app.py:2539** `_bubble_busy` - `pass` - Bubble busy check can briefly mis-handle inline input; no data loss.
- **src/app.py:2794** `on_vision_flash` - `pass` - Vision flash styling failure; visual only.
- **src/app.py:2803** `_restore_bubble_style` - `pass` - Bubble style restore failure; visual only.
- **src/app.py:2850** `_audio_busy` - `return False` - Audio-busy UI check can be briefly wrong; no data loss.
- **src/app.py:2880** `_check_frame_config` - `return` - Frame-config poll failure; live frame edit may be missed.
- **src/app.py:2887** `_check_frame_config` - `return` - Frame-config poll failure; live frame edit may be missed.
- **src/app.py:1083** `say_proactive` - `pass` - Proactive mood emit failure; only mood accent lost.
- **src/app.py:1098** `_choose_proactive` - `snap = None` - Proactive chooser uses no state snapshot; falls back to pools.
- **src/app.py:1205** `generate_proactive` - `instruction = ''` - Proactive instruction missing; generated proactive falls back.
- **src/app.py:1324** `__init__` - `pass` - Input max-length fallback; minor UI limit.
- **src/avatar/vrm_renderer.py:1166** `_poll_cursor` - `return` - Cursor poll failure just skips this sample.
- **src/body_tags.py:136** `_load_exp3_ops` - `continue` - One invalid expression op is skipped.
- **src/core/agenda.py:104** `reload_config` - `raw = {}` - Bad agenda config uses defaults.
- **src/core/agenda.py:145** `parse_hhmm` - `return None` - Invalid HH:MM is treated as no block.
- **src/core/agenda.py:117** `reload_config` - `pass` - Bad agenda config reload uses defaults.
- **src/core/aliveness.py:73** `load_config` - `raw = {}` - Bad aliveness config uses disabled defaults.
- **src/core/aliveness.py:144** `_spoken_text` - `return text.strip()` - Spoken-text normalization fallback.
- **src/core/audio.py:106** `decode_envelope` - `logger.debug(f'Lip-sync envelope decode failed (using flap): {e}') \| return None` - Lip-sync envelope decode falls back to mouth flap.
- **src/core/audio.py:540** `_cue_beat` - `beat = 0.25` - Cue-beat config failure uses 0.25 s.
- **src/core/audio.py:325** `say` - `cfg = None` - SFX config failure disables cue splicing.
- **src/core/audio.py:393** `_effective_speed` - `return speed` - Mood-speed lookup failure uses base speed.
- **src/core/circadian.py:93** `reload_config` - `raw = {}` - Bad circadian config uses defaults.
- **src/core/circadian.py:123** `_hour_match` - `return False` - Invalid hour match means no circadian block.
- **src/core/commands.py:290** `cmd_reload` - `return CommandResult(success=False, message=f'? Reload failed: {e}', speak=False)` - Reload failure returns a visible CommandResult.
- **src/core/config.py:40** `_cuda_available` - `return False` - CUDA probe failure correctly selects CPU Whisper.
- **src/core/config.py:666** `_load_personality` - `logger.debug('aliveness closeness tiers unavailable: %s', e)` - Aliveness closeness tiers fallback; base tiers remain.
- **src/core/drag_physics.py:167** `load_config` - `raw = {}` - Bad drag-physics config uses defaults.
- **src/core/fact_extraction.py:173** `_cosine_from_hit` - `distance_to_cosine = None` - distance_to_cosine import fallback; local math still works.
- **src/core/interruption.py:57** `reload_config` - `raw = {}` - Bad interruption config uses defaults.
- **src/core/interruption.py:70** `reload_config` - `pass` - Bad interruption config uses defaults.
- **src/core/memory_hygiene.py:102** `_candidates` - `data = None` - Malformed JSON falls through to line-based parsing; intentional fallback.
- **src/core/recording.py:352** `__init__` - `logger.info('openwakeword not available ? using Whisper-based wake-word detection. Install with: pip install openwakeword')` - openwakeword missing falls back to Whisper wake word, with an INFO line.
- **src/core/recording.py:217** `record_until_silence` - `extra = 0.0` - Bad mute_s value becomes 0; no crash.
- **src/core/sfx.py:114** `_compile_words` - `return ()` - Bad SFX word map ignored.
- **src/core/sfx.py:401** `has_clip` - `return False` - No clip means token stays spoken, as designed.
- **src/core/sfx.py:386** `stop_all` - `pass` - stop_all cleanup failure ignored.
- **src/core/sound_splice.py:41** `_find_spans` - `continue` - Invalid regex span skipped.
- **src/core/sound_splice.py:59** `_find_spans` - `continue` - Invalid cue span skipped.
- **src/core/threads.py:58** `reload_config` - `raw = {}` - Bad thread config uses defaults.
- **src/core/threads.py:140** `parse_extraction` - `pass` - Unparseable extraction means no topic.
- **src/core/threads.py:198** `load` - `continue` - One invalid thread timestamp is skipped.
- **src/core/threads.py:206** `load` - `pass` - Invalid delivered_at leaves delivered_at=None; thread still loads.
- **src/core/threads.py:72** `reload_config` - `pass` - Bad thread config value uses default.
- **src/core/turn_taking.py:87** `reload_config` - `raw = {}` - Bad turn-taking config uses defaults.
- **src/core/turn_taking.py:105** `reload_config` - `pass` - Bad turn-taking config uses defaults.
- **src/core/verbosity.py:86** `reload_config` - `raw = {}` - Bad verbosity config uses defaults.
- **src/core/verbosity.py:92** `reload_config` - `pass` - Bad verbosity config uses defaults.
- **src/core/websearch.py:61** `reload_config` - `raw = {}` - Bad websearch config uses defaults.
- **src/core/websearch.py:153** `_clean_hit` - `return None` - Bad hit is skipped.
- **src/core/websearch.py:254** `_from_iso` - `return datetime.min` - Bad cache timestamp becomes datetime.min (expired).
- **src/core/websearch.py:166** `_normalized_hits` - `clean = None` - Bad hit normalization is skipped.
- **src/core/websearch.py:294** `_load` - `pass` - Corrupt cache load is ignored.
- **src/core/websearch.py:313** `_save` - `pass` - Cache save failure only loses cache.
- **src/core/websearch.py:332** `put` - `max_entries = 200` - Bad cache max_entries fallback.
- **src/core/websearch.py:305** `_save` - `ordered = list(entries.items())` - Bad cache entry list fallback.
- **src/core/websearch.py:73** `reload_config` - `pass` - Bad websearch config uses defaults.
- **src/core/websearch.py:125** `parse_decision` - `data = None` - Unparseable classifier means no search.
- **src/core/whisper_cache.py:38** `load_cached` - `log.info('Whisper model not cached; downloading (%s)', exc) \| model = model_cls(model_size_or_path, device=device, compute_type=comput` - Cache miss logs INFO and downloads; expected.
- **src/doctor.py:73** `load_env` - `pass` - Doctor .env load failure ignored.
- **src/doctor.py:123** `check_voice_id` - `personality_voice = ''` - Doctor voice-id read fallback.
- **src/doctor.py:151** `check_tts_model` - `known = ('speech-1.5', 'speech-1.6', 's1', 's2-pro')` - Doctor known-model fallback.
- **src/doctor.py:284** `_wav_seconds` - `pass` - WAV duration diagnostic fallback.
- **src/doctor.py:296** `_wav_seconds` - `pass` - WAV duration diagnostic fallback.
- **src/doctor.py:312** `_play_wav` - `return f'could not play: {e}'` - Doctor audio playback failure returns a message.
- **src/doctor.py:345** `check_whisper` - `repos = []` - Doctor cached-repo fallback.
- **src/doctor.py:417** `_device_rows` - `return []` - Device rows fallback empty in diagnostics.
- **src/doctor.py:511** `use_colour` - `return False` - Colour support fallback.
- **src/doctor.py:525** `_enable_windows_ansi` - `pass` - ANSI enable failure ignored.
- **src/doctor.py:577** `run_checks` - `config = None` - Doctor config fallback.
- **src/gui/runtime.py:38** `_is_ignored_long` - `return False` - State snapshot failure means not ignored; proactive still rate-limited.
- **src/gui/startup.py:60** `import_keyboard` - `return (None, exc)` - keyboard import failure returned to caller, which logs a warning.
- **src/gui/startup.py:40** `handle` - `pass` - Crash-handler failure after writing the crash report is harmless.
- **src/gui/widgets.py:60** `update_art` - `pass` - Art update failure leaves previous frame; visual only.
- **src/live2d_face.py:1598** `_get_music_pos` - `return None` - Music position unavailable; lip sync uses fallback.
- **src/live2d_face.py:1660** `hit_test` - `return True` - Hit-test failure assumes hit; safe for interaction.
- **src/live2d_face.py:1115** `_log_param_ranges` - `logger.info(f'  param {p:>16}: <unavailable: {e}> ')` - Diagnostic parameter-range logging failure only.
- **src/memory/vector_store.py:261** `_collection_space` - `return 'l2'` - Collection-space metadata unreadable; assumes L2.
- **src/she.py:432** `_record_voice` - `tail_window = 12.0` - Bad tail_window_s uses 12 s default.
- **src/she.py:474** `_record_voice` - `end_s = 1.6` - Bad end_silence_s uses 1.6 s default.
- **src/she.py:478** `_record_voice` - `grace = 3.0` - Bad max_grace_s uses 3 s default.
- **src/she.py:528** `system_message` - `long_turn = False` - Verbosity config failure means normal short mode.
- **src/she.py:638** `_prompt_budget_config` - `logger.debug('Prompt budget config unavailable: %s', e) \| return dict(prompt_budget.DEFAULTS)` - Prompt-budget config failure uses safe defaults.
- **src/she.py:696** `_finalize_prompt_report` - `usage = getattr(self.model, 'last_usage', {}) or {}` - Token-usage metrics fallback only.
- **src/she.py:705** `_finalize_prompt_report` - `finish = str(getattr(self.model, 'last_finish_reason', '') or '')` - Finish-reason metrics fallback only.
- **src/she.py:795** `_verb_command` - `return False` - Verbosity config import failure disables /long; expected fallback.
- **src/touch_reactions.py:83** `load_escalation` - `raw = {}` - Bad escalation config uses defaults.
- **src/touch_reactions.py:476** `load_spoken` - `raw = {}` - Bad spoken config uses defaults.
- **src/vision/screen_capture.py:141** `active_window_rect` - `return None` - Windows active-window query failure returns None; optional.
- **src/vision/screen_capture.py:155** `cursor_pos` - `return None` - Cursor query failure returns None; optional.
- **src/vision/screen_capture.py:191** `_enum_monitor_work_areas` - `return []` - Monitor enumeration failure returns []; optional.
- **src/vision/screen_capture.py:206** `monitor_work_areas` - `return []` - Monitor work areas fallback empty.
- **src/vision/screen_capture.py:400** `capture` - `pass` - Screen capture failure returns None; optional.

