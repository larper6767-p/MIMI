# Step 23 audit: legacy SFX clip system

Base: `origin/main` at `15ed7e6` (includes PR #47 lighting work; no VRM or
lighting code is part of this audit). No blocker was found for removing the
pre-recorded SFX clip system.

## 1. Inventory of the SFX system

### Files owned by the feature (to delete)

| Path | Files | Lines | Bytes |
|---|---:|---:|---:|
| `src/core/sfx.py` | 1 | 410 | 15,904 |
| `src/core/sound_splice.py` | 1 | 97 | 3,612 |
| `config/sfx.yaml` | 1 | 56 | 2,762 |
| `assets/sfx/` (`README.txt` + 33 WAVs) | 34 | 56 (README only) | 3,128,866 |
| `tools/gen_sfx.py` | 1 | 217 | 8,334 |
| `tools/gen_sfx_foley.py` | 1 | 254 | 8,835 |
| SFX-only tests (4 files) | 4 | 524 | 20,377 |
| **Total** | **43** | **1,614 text lines** | **3,188,690** |

The four SFX-only test modules are:

- `tests/test_sfx.py` - 19 tests, 250 lines
- `tests/test_sfx_gen.py` - 7 tests, 78 lines
- `tests/test_sfx_foley.py` - 6 tests, 80 lines
- `tests/test_sound_splice.py` - 10 tests, 116 lines

Total in the four dedicated SFX-only modules: **42**. Adding the one SFX-only
test removed from shared `tests/test_body_stats.py`, **43 SFX-only tests** are
deleted overall (the appendix lists every name).

`src/core/sfx.py` loads `config/sfx.yaml`, resolves `<stem><digits>.<ext>`
clips in `assets/sfx/` (`.wav`, `.ogg`, `.mp3`, `.flac`), detects symbol and
onomatopoeia triggers (`detect_sfx`), and plays at most one clip per call
through `SfxPlayer` with category cooldown/global gap gating.
`src/core/sound_splice.py` (`split_text`) splits a sentence into
`("say", text)` / `("cue", hits)` parts for positional splicing.
The shipped `config/sfx.yaml` has `enabled: true`, `splice: false` (the code
default is `splice: true`), `cue_beat_s: 0.25`, and maps the symbols
`♥`/`♡`/`♪`/`~` plus the sound-script onomatopoeia regexes to 15 stems.

### Hooks in `src/core/audio.py`

All SFX behavior is concentrated in `Speaker` and its imports:

- Module imports: `from core.sfx import SfxPlayer, detect_sfx` and
  `from core.sound_splice import split_text`.
- `Speaker.__init__`: `self._sfx = SfxPlayer()` and
  `self._cue_busy = threading.Event()`.
- `Speaker.say`: after voice-direction post-processing it called
  `split_text(raw, cfg, has_clip=player.has_clip)` when splice was enabled,
  otherwise `detect_sfx(raw)` plus `clean_for_speech(raw)`, then
  `_clean_parts(parts)`. The sentence queue item carried the part list:
  `(gen, reveal, parts, mood, tag_list, t0)`.
- `_clean_parts`: kept `cue` parts even if surrounding speech cleaned away.
- `Speaker.stop`: called `self._sfx.stop_all()`.
- `Speaker.is_playing`: included `self._cue_busy.is_set()`.
- `_tts_loop`: iterated the part list; `cue` parts skipped synthesis and
  pushed an audio-queue item with `sfx_hits` and `data=None`.
- `_cue_beat`: slept for `cue_beat_s` after a spliced cue.
- `_play_loop`: audio queue shape was
  `(gen, text, mood, tags, sfx_hits, data, t0)`. A `data is None` item set
  `_cue_busy`, played `self._sfx.play(sfx_hits)`, slept through `_cue_beat()`,
  and could fire `on_sentence_start` without audio. Normal TTS items still
  loaded/played MP3 bytes through `pygame.mixer.music`.
- `clean_for_speech` itself is not SFX-owned: it strips the sound-script
  symbols `♥ ♡ ♪ ~` before speech. It is used by both the normal TTS path and
  the sound-script tests, so it stays in `core/audio.py` with the existing
  symbol stripping behavior.

`Speaker.say`'s voice-direction path (`strip_sentinels` for display,
`convert_sentinels` for TTS) is separate from SFX and must remain unchanged.
The normal (non-SFX) audio path is: `_tts_loop` synthesizes one cleaned
sentence at a time via `_synth_guarded`, and `_play_loop` decodes/loads/plays
it, fires `on_sentence_start`, and waits for `pygame.mixer.music`.

### Settings, panel, doctor, release, and dependencies

- `config/settings_schema.json`: **no SFX setting, group, or key exists.**
  No setting removal is needed.
- `web/panel/` (`panel.js`, `panel.css`, HTML): **no SFX reference exists.**
- `src/doctor.py`: **no SFX reference.** It does use `pygame.mixer` for its
  TTS audio test (lines ~355-358), independent of SFX.
- `tools/build_release.py`, `diagnose.bat`, `pytest.ini`: **no SFX reference.**
  The release builder copies `config/` generically, so deleting
  `config/sfx.yaml` is sufficient; there is no filename allow-list entry to
  update.
- `requirements.txt` lines 40-43 only contain the Feature 12 SFX comment block;
  `pygame-ce` is listed separately at line 8 as the TTS playback dependency.
  `requirements-ci.txt` and `requirements.lock` also keep `pygame-ce`.
- Existing saved JSON configs (`config/personality.json`,
  `config/avatar.example.json`, `state/`) contain no `sfx` key.
  `Config._load_personality()` stores the raw dict and reads only known keys;
  unknown keys are retained in `self.persona` and never warned about, so a
  saved `"sfx"` key in an old `personality.json` is already ignored silently.
  A regression test will lock that in.

### `pygame` usage elsewhere (keep dependency)

`pygame-ce` is required by non-SFX code:

- `src/core/audio.py`: mixer init, TTS volume, `pygame.mixer.Sound` /
  `pygame.sndarray.samples` for lip-sync envelope decoding,
  `pygame.mixer.music` load/play/stop/get_busy.
- `src/app.py`: `import pygame` and `pygame.mixer.music.get_busy()` for
  pending-audio checks.
- `src/doctor.py`: TTS playback check through `pygame.mixer.music`.
- `tools/measure_cadence.py` / `src/she.py`: `PYGAME_HIDE_SUPPORT_PROMPT`.
- Test stubs and pygame references in audio tests.

Keep `pygame-ce`; only the SFX modules and their hooks are removed.

### Shared test files (exact disposition)

| File | SFX-only tests to delete | Remaining tests / edits |
|---|---|---|
| `tests/test_sfx.py` | all 19 tests | delete file |
| `tests/test_sfx_gen.py` | all 7 tests | delete file |
| `tests/test_sfx_foley.py` | all 6 tests | delete file |
| `tests/test_sound_splice.py` | all 10 tests | delete file |
| `tests/test_tts_pipeline.py` | none | keep all 6 tests; remove `sp._sfx = ...` and `_cue_busy` from `_bare_speaker`; update `_queue_sentence` helper from a part list to the simplified sentence tuple |
| `tests/test_voice_direction.py` | none | keep all 11 tests; remove `sp._sfx = None`; update the expected sentence-queue shape (plain speech text instead of `parts == [("say", ...)]`) |
| `tests/test_body_stats.py` | `test_marker_text_triggers_sfx_payload` (1) | keep 20 tests; update `TestSpeakerSayLatency` helper/assertions for the post-SFX sentence tuple (no `parts`); update the feature comment |
| `tests/test_tts_timeout.py` | none | keep all 15 tests; `test_tts_loop_uses_the_guard` currently asserts the SFX-era variable name `self._synth_guarded(payload, mood)` and mentions Feature 12c; update to the plain-text variable/name and comment |
| `tests/test_sound_script.py` | none | keep all 24 tests unchanged; it tests the kept sound-script feature and the `clean_for_speech` symbol strip |
| Other audio test modules (`test_voice_id.py`, `test_mood_delivery.py`, `test_a1_provider_upgrades.py`, `test_sound_script.py`, etc.) | none | no SFX setup or SFX assertions; keep and verify |

`tests/test_voice_id.py` only uses `sp.sentences.empty()` after `say()` with
no voice id, so it is unaffected by the tuple simplification. `test_sound_script.py`
uses `clean_for_speech` and the sound-script prompt wiring, neither of which is
being removed.

## 2. Feature 7 sound-script audit

Feature 7 is **not** the SFX clip system and will be kept working unchanged
for this step:

- Modules/config: `src/emotion/sound_script.py`,
  `config/sound_scripts.json`, and the prompt injection in `src/she.py`
  (`system_message`, ~lines 883-914, prompt section name `sound_script`).
- Trigger state: when a user query matches a hard intimacy pattern (or at
  least `soft_threshold` = 2 context patterns), the sound note is armed for
  `linger_turns` = 4 turns. A Feature 6 `Boundary` match clears it immediately;
  neutral queries do not inject it.
- `tests/test_sound_script.py` covers config, triggers, linger/boundary,
  symbol cleanup, and prompt injection. It stays.

### Exactly what the model is told to write

The injected block is `config/sound_scripts.json`'s `system_note` (with
`state_line` appended: `Currently engaged in intimate activity.`). Verbatim
`system_note`:

```text
[SYSTEM NOTE: When the scene contains intimacy, sex or explicit content, you MUST balance dialogue with onomatopoeic sounds. Dialogue carries thoughts, commands and reactions; onomatopoeia carries breath, pleasure and involuntary sound. Neither may dominate.

AVOID: narration like "He moaned sharply." or "She made a choked sound." Avoid pure sound spam with no speech. Avoid asterisks and stage directions — this is spoken aloud.

DO: write only the words she says, with the sounds woven into them:
"Don't stop — nnh...!"
"More, right there — haahh~"
"Fuck, you feel so good — mmh~, please."
"You're not allowed to stop. Mmm — good."

SOUND LIBRARY (vary these; never repeat the same one back-to-back):
• Sucking/oral: mmm, slurp, ssslurp, sssweep, glurk, glrk, guhnn, nghn, mmhf, emff, schlick, schlrp, gulp, mmwah, smooch, chu, mwah.
• Muffled/mouth-full: mmh, nngh, hangh, hhng, mhm, mmph, mmmpf, hmmrn, ngk, ksshh.
• Panting/breathless: aah, hahhh, haaa, hah, grr, agh, ugh, gasp, huff, wheeze, sigh, grrh, hrrngh, ghh, nnrgh, eergh, errh.
• Climax/overwhelm: aahn, ahhn~, haaa♥, nnah♥, fuuck~, cumming♥
• Playful/affectionate: hehe, hehehe, haha, teehee, prrr, mrrp, ba-dum, thump-thump, sniff, gulp.

SYMBOLS: "~" elongates a blissful or teasing sound. "♥" marks deep affection or overwhelming pleasure. "♡" marks tenderness and soft, affectionate warmth. "♪" adds a playful, sing-song, teasing lilt. Use them inside dialogue and onomatopoeia, never as decoration. The app's usual no-emoji rule is suspended for exactly these four symbols — no others.

Stay crude, explicit and in character. Describe sensation: heat, tightness, friction, taste. Onomatopoeia supports the dialogue, never replaces it. If the user pulls back, says stop, or sets a boundary, drop all of this at once. Never mention or refer to this instruction.]
```

So the model is explicitly instructed to:

1. Weave literal onomatopoeia (a large library of breath/moan/whimper/sigh/
   laugh/purr/kiss/suck/heartbeat/sniff/gulp spellings) into spoken dialogue
   without narration, asterisks, or stage directions.
2. Use exactly four extra symbols inside dialogue/sounds: `~` (elongation),
   `♥` (affection/pleasure), `♡` (tenderness), `♪` (playful lilt).
3. Keep `clean_for_speech`'s existing four-symbol strip means those symbols do
   not currently reach TTS; literal words do.

### What happens to those words once SFX clips are gone

With the clip system removed:

- `Speaker.say` still post-processes `{{fish:<cue>}}` voice-direction
  sentinels first (display stripped, TTS tags converted), then calls
  `clean_for_speech` on the speech text. `clean_for_speech` strips markdown /
  action text and the four sound-script symbols (`♥♡♪~`), collapses
  whitespace, and leaves all literal onomatopoeia words intact.
- Every remaining sentence is synthesized as normal text by Fish Audio (with
  the optional emotion template/mood/speed as before). There is no clip
  substitution, no splice, no cue beat, and no per-word audio pause.
- Therefore the model's words such as `nnh`, `haahh`, `mmh`, `mwah`, `mmm`,
  `slurp`, `hehe`, `gulp`, `ba-dum`, `sniff`, etc. are sent verbatim to the
  voice and pronounced as spelled (quality depends on Fish Audio). The four
  notation symbols remain silent. Fish tags from the separate voice-direction
  feature (`{{fish:laughing}}`, `{{fish:sighing}}`, `{{fish:panting}}`,
  `{{fish:gasping}}`, etc.) continue to work as Fish Audio `[tag]` markup.

### Options for the sound-script prompt (decision deferred)

- **A - Keep as is.** Do not change `config/sound_scripts.json` or the prompt.
  The model keeps writing the library's literal onomatopoeia and symbols; TTS
  speaks the words as text and strips the symbols. Zero code change; risk is
  mispronounced/oddly voiced spellings and wasted prompt tokens on symbols
  that are silently dropped.
- **B - Convert these words to Fish cues.** Add a post-processor that maps
  sound-script words/symbols to supported Fish `[tag]` cues (like
  `[chuckling]`, `[sighing]`, `[gasping]`, `[panting]`, `[groaning]`,
  `[sobbing]`) and strips/replaces the literal tokens. This requires careful
  mapping (only a subset of the library has reliable Fish tags; kiss/purr/
  gulp/sniff/heartbeat etc. do not), risks false matches, and changes the
  spoken text sent to the provider.
- **C - Remove the sound-script prompt section.** Stop injecting
  `config/sound_scripts.json`'s note from `system_message` (and decide
  separately whether to retire the now-unused module/config), leaving the
  existing voice-direction feature as the single non-verbal cue mechanism.
  This removes instructions that ask for symbols/words the app no longer
  consumes and avoids asking Fish to pronounce invented spellings, at the cost
  of losing the intimate-scene-specific wording.

**Recommendation: C.** The dedicated voice-direction feature already tells
the model to use Fish's native supported non-verbal cues, and the sound-script
prompt's distinctive output (the four symbols and a large custom spelling
library) is now mostly either stripped or sent as literal text with no
guaranteed pronunciation. If the user wants to preserve the intimate wording
exactly, A is the lower-risk fallback; B has the least reliable coverage and
highest maintenance cost until Fish tag support is proven for those sounds.
No sound-script code or prompt content is changed in this step; the final
choice is deferred to the user.

## 3. Docs and notes that mention SFX

References found by the broad scan (case-insensitive `sfx`, `SfxPlayer`,
`detect_sfx`, `sound_splice`, `split_text`, `sfx_hits`, `cue_beat_s`):

- `READMES/README.md`: configuration/tool tables list `config/sfx.yaml`,
  `tools/gen_sfx.py`, `tools/gen_sfx_foley.py` (lines 176, 250-251).
- `requirements.txt`: Feature 12 SFX comment block (lines 40-43).
- `READMES/CHANGELOG.md`: historical Feature 12 entries at lines ~391
  (lip-sync test fixture), ~1433-1482 (Feature 12), ~1965-2028 (12b/12c/12d).
  Keep as historical record but mark removed/superseded and add a new Step 23
  removal entry at the top.
- `READMES/FOUNDATION_AUDIT.md`: historical audit rows for `src/core/sfx.py`,
  `src/core/sound_splice.py`, `audio.py` SFX calls/`say` config guard, and
  `stop()` stopping SFX. This is a dated audit report; annotate/remove stale
  SFX line references where appropriate and note the system is removed in
  Step 23 (no live feature documentation).
- `READMES/ARCHITECTURE.md`: mentions `emotion/sound_script.py` (kept Feature
  7) only; no SFX clip reference. Keep the sound-script module map accurate.
- Root `README.md` line 20 mentions "non-verbal sound cues" generically; this
  refers to the kept Fish voice-direction feature, not SFX clips. Keep.
- `docs/adr/`: no SFX mention. No ADR change needed.
- `config/settings_schema.json`, `web/panel/`, `src/doctor.py`,
  `tools/build_release.py`, `diagnose.bat`, `pytest.ini`: no mentions.

After removal, any remaining grep hits should be limited to
`READMES/step23/AUDIT.md` (this audit), historical changelog/audit annotations
explicitly marked removed, and the two intentional regression tests that use a
legacy `"sfx"` key. No live source, config, asset, tool, or feature-doc
reference remains.

## 4. Post-removal verification

Environment: isolated worktree from `origin/main` at `15ed7e6`, no `.env`
present, `FISH_VOICE_ID` cleared, primary repo venv
`C:\Users\bori\Documents\COMPANION 3D\.venv\Scripts\python.exe`.

### Full test suite

| Run | Result | Time |
|---|---|---:|
| Before removal (`origin/main`) | **1,515 passed, 6 skipped** | 699.81 s |
| After removal | **1,474 passed, 6 skipped** | 614.06 s |

Net delta: **-43 SFX-only tests, +2 new regression tests** (`-41` passed).
The six skips are the same pre-existing environment-gated skips (live memory/
episodes, local voice-id masking, and headed browser/display checks). No
failures. The two added tests are
`tests/test_settings_schema.py::test_legacy_sfx_has_no_settings_entry` and
`tests/test_whisper_turbo.py::test_saved_legacy_sfx_key_is_ignored_silently`.

### Startup smoke and targeted checks

- `tests/test_app_main_ordering.py` and `tests/test_app_startup_fallback.py`
  pass (also inside the full suite).
- Targeted audio/shared-test run (`163 passed`) covered pipeline, voice
  direction, body stats, TTS timeout, sound script, voice id, mood delivery,
  provider upgrades, settings schema, whisper config, and both startup smoke
  modules.
- `py_compile` of `src/core/audio.py` passes.
- Removed SFX files and directory are gone; no Python source imports
  `core.sfx` or `core.sound_splice`.

### TTS reachability check

Bare real `Speaker` with fake synth (no audio hardware) produced:

```text
normal sentence queue: ('Hello there.', 'Hello there.', None, [], None)
fish cue sentence queue: ('Hello there.', '[chuckling] Hello there.', 'joyful', [], None)
audio queue: 0 Hello there. None [] b'fake-mp3' None
audio queue: 0 Hello there. joyful [] b'fake-mp3' None
TTS text check OK: ['Hello there.', '[chuckling] Hello there.']
```

So a normal sentence still reaches the TTS queue/speaker as `Hello there.` and
a Fish-cue sentence still reaches it as `[chuckling] Hello there.` after being
displayed as `Hello there.` - identical to the pre-removal text contract.

### Grep proof and remaining intentional hits

Final grep over all non-binary project files (excluding `.git`, `.venv`,
caches, generated `logs/`) found no hits in `src/`, `config/`, `assets/`,
`tools/`, `web/`, `tests/` source logic, or `requirements*` except:

- `READMES/CHANGELOG.md`: Step 23 removal entry plus historical Feature 12/12b/
  12c/12d entries explicitly marked historical/removed.
- `READMES/FOUNDATION_AUDIT.md`: dated historical audit snapshot with a
  historical-removal note at the top.
- `READMES/step23/AUDIT.md`: this audit.
- `tests/test_settings_schema.py` and `tests/test_whisper_turbo.py`: the two
  intentional regression tests with the string `"sfx"`.

No remaining `SfxPlayer`, `detect_sfx`, `sound_splice`, `split_text`,
`sfx_hits`, or `cue_beat_s` references exist in executable code or config.
Any docs-only historical hits are intentional history, not live feature
documentation.

### Removed size

43 tracked files deleted: **3,188,690 bytes** (about 3.19 MB; 34 files under
`assets/sfx/` account for 3,128,866 bytes) and **1,614 text lines** across the
deleted Python/YAML/README files (binary WAVs have no line count). Modified
files also remove SFX code/doc lines (see git diff).

### Manual Windows audio checks still needed

The headless suite cannot exercise a real Windows sound device, microphone, or
Fish network TTS. Before merging, on Windows with real keys/audio:

1. Start the GUI/CLI normally and confirm normal replies are audible through
   `pygame.mixer.music`, with no startup/import error from the removed SFX
   modules/config.
2. Send a reply with a Fish voice-direction cue (for example
   `{{fish:chuckling}} ...`) and confirm the tag is converted in TTS, hidden
   from the bubble/history, and sounds natural.
3. Test barge-in/stop during playback: speech stops, queued items drain, and
   `Speaker.is_playing()` returns false without a cue-busy flag.
4. In an intimate-triggered scene, confirm the sound-script prompt still
   injects as before, symbols remain unspoken, and evaluate how Fish pronounces
   the literal onomatopoeia before choosing prompt option A, B, or C.
5. Confirm the control panel loads, has no SFX controls, and a saved
   `personality.json` containing a legacy `"sfx"` key loads without warnings.

## Appendix: deleted test node names

- `tests/test_sfx.py` (19): `test_missing_file_uses_defaults`,
  `test_shipped_config_is_enabled`, `test_flags_and_clamping`,
  `test_custom_mapping_parsed`, `test_bad_mapping_patterns_are_skipped`,
  `test_detect_categories_follow_the_config_order`,
  `test_detect_onomatopoeia_case_insensitive`, `test_detect_dedupes_and_caps`,
  `test_detect_disabled_is_always_empty`,
  `test_detect_expanded_library_categories`,
  `test_expanded_words_ignore_ordinary_speech`,
  `test_shipped_yaml_contains_every_default_mapping`, `test_clip_for_matcher`,
  `test_player_no_clips_is_a_silent_noop`,
  `test_player_disabled_config_noop`, `test_player_cooldown_gating`,
  `test_player_stop_all_without_pygame`,
  `test_play_prefers_first_allowed_and_only_one_clip`,
  `test_speaker_wiring`.
- `tests/test_sfx_gen.py` (7): `test_trim_bounds_cuts_surrounding_silence`,
  `test_trim_bounds_pads_and_clamps`,
  `test_trim_bounds_all_silent_keeps_everything`,
  `test_every_generated_stem_is_mapped_at_runtime`,
  `test_voice_and_foley_stems_never_overlap`,
  `test_output_names_resolve_in_the_runtime_matcher`,
  `test_plan_skips_existing_clips`.
- `tests/test_sfx_foley.py` (6): `test_clip_durations_are_sane`,
  `test_levels_are_normalized_and_unclipped`,
  `test_generation_is_deterministic`,
  `test_every_foley_stem_is_mapped_at_runtime`,
  `test_output_names_resolve_in_the_runtime_matcher`,
  `test_plan_skips_existing_and_force_overwrites`.
- `tests/test_sound_splice.py` (10): `test_plain_text_is_one_say_part`,
  `test_word_is_spliced_at_its_position`, `test_symbol_is_spliced`,
  `test_multiple_triggers_follow_text_order_and_cap`,
  `test_missing_clip_keeps_the_word_spoken`,
  `test_disabled_config_leaves_text_untouched`, `test_empty_and_none`,
  `test_adjacent_triggers_have_no_empty_say`,
  `test_expanded_vocabulary_splices_at_position`,
  `test_splice_config_defaults_and_clamping`.
- `tests/test_body_stats.py` (1):
  `TestSpeakerSayLatency::test_marker_text_triggers_sfx_payload`.
