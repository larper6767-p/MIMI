# Behavior Director Architecture

This document describes the autonomous behavior system for Evelyn's VRM pet
(with a clean sprite fallback) so the body/brain split stays clear. Body output
is semantic; native bone names, signs, and clamping belong to the VRM map.

## The split

- **`src/behavior_state.py`** - the *brain*: a pure, internal-state model
  (valence / arousal / engagement) with no GL/Qt/clock. It does NOT touch the
  model. All time flows through `BehaviorState.update(dt)`.
- **The behavior director (`src/behavior_director.py`)** - the *body*: reads the
  state outputs and emits only renderer-neutral `DIRECTOR_INTENTS` (`head.*`,
  `eyes.*`, `eye.*.open`, `body.*`, `chest.*`, `breath`). It owns priorities,
  blinks, gestures, and speaking behaviour within the motion budget.

```text
 mood tags / F9 / click-drag / mic(recording) / speaking
        |  (explicit event inputs)
        v
  BehaviorState   (pure axes, half-life decay)
        |  (state_factor, blink_rate, sway_*, breathing_depth,
        |   fidget_rate, gaze, valence_motion)
        v
  behavior director   (per-intent ownership, motion budget)
        |  (semantic additive/override intents, blink/wink state)
        v
  VRM renderer -> VrmMap -> normalized humanoid bones / lookAt / expression
```

## `valence_motion` - single definition

`valence_motion(v) = clamp01(0.5 + 0.5 * valence)`

- happy (`valence ~ +1`) -> `1.0`
- neutral (`valence ~ 0`) -> `0.5`
- sad (`valence ~ -1`) -> `0.0`

It is the shared scalar that *suppresses* motion when the model is sad or low
arousal. It is defined once in `BehaviorState.valence_motion()` and used by
`state_factor()`, `sway_amplitude()`, `sway_speed()`, `fidget_rate()` and
`blink_rate()`. Tests and the director use the same method - there is no second
copy.

## `state_factor` and the motion budget

```text
final_motion = liveliness x state_factor   (capped by the director's budget)
state_factor = max( state_floor,
                    (0.6 + 0.4*valence_motion)
                  * (0.5 + 0.5*arousal)
                  * (0.4 + 0.6*engagement) )
```

- `state_floor` (default `0.35`) guarantees the pet never **freezes** down to
  nothing when alone, even at zero arousal / very negative valence.
- The engagement term mostly changes **what kind** of behaviour happens (see gaze
  rule) rather than only scaling the amount - so a high-engagement pet looks at
  you, a low-engagement/idle-long one wanders.

## Decay (half-lives, exponential toward baseline)

Config `half_lives`: `valence 240 s`, `arousal 90 s`, `engagement 120 s`.
`z' = z + (target - z) * (1 - 2^(-dt/half_life))` - an exact exponential, so the
raw axes and `state_factor` are **independent of step size** (10 x 0.1 s ~
1 x 1.0 s).

Axes decay back to:
- valence -> closeness-based baseline (`_val_base`, ~0),
- arousal -> `0.5` (neutral),
- engagement -> a condition-dependent target: `1.0` while listening/speaking,
  else the idle / ignored / idle-long floor.

Event inputs are *impulses*: a mood tag applies fully when the mood **changes**,
with diminishing returns on repeats (idle = 0). No transient mood is persisted.

## Gaze rule (approved)

Gaze is driven by `BehaviorState.gaze()` and enacted by the director:

- **While speaking** - hold gaze **toward the viewer** (straight ahead) with
  small saccades; light nods on sentence starts. Cursor tracking wins when the
  cursor is near the pet and moving.
- **While listening** (user speaking - recording state from
  `core/recording.py`) - attentive posture and gaze toward the viewer.
- **Ignored / idle-long** - wandering gaze away from the viewer; the longer the
  idle, the more the gaze wanders (higher intensity at `idle_long_after_s`).

## Director rules

- Never emit native renderer or physics parameter names. The director may emit
  only names in `DIRECTOR_INTENTS`; `VrmMap` clamps values and translates them to
  normalized humanoid-bone offsets, lookAt yaw/pitch, and expression weights.
- Closed blink reaches exactly `0.0`; a wink suppresses blink only for its eye.
- A gesture owns only the intents it uses; breathing/sway continue on the rest.
- Config `behavior_director true/false` controls whether the director path or
  the legacy idle path drives the renderer.
- `caps=None` means no renderer capabilities are known (sprite fallback or
  pre-load): body actions are unavailable and the BODY prompt is empty. Mood
  tags remain independent.

## Director integration (VRM renderer)

`src/avatar/vrm_renderer.py` owns a `BehaviorDirector` and holds the shared
`BehaviorState`. When the VRM renderer is live, each timer tick composes one
frame:

1. Feed the active wink screen-side into `director.set_wink_side(...)` so blink
   is suppressed only for the winked eye.
2. `behavior_state.update(dt)` and speaking/listening state are updated.
3. `frame = director.update(dt, state)` provides semantic additive/override
   intent maps plus blink values. Blink maps to `eye.left.open` /
   `eye.right.open`; `None` means that eye is owned elsewhere (wink/touch).
4. Timed body actions/gestures, lip sync, and eased cursor gaze layer on top,
   then `VrmMap` clamps the composed frame and sends exactly one `set_intents`
   command to the VRM web page.

### Per-intent priority

Mood/expression layers set the base; director idle drift + gaze add semantic
intents; cursor gaze adds attention offsets; timed gestures/actions run last
and override only the intents they own. Breathing and blink are independent of
liveliness so the pet never looks statue-like at the "Still" preset.

### Semantic safety boundary

The director emits **only** semantic `DIRECTOR_INTENTS`; no `raw.*` escape
hatch or native parameter vocabulary remains in the director or body-action
config. `config/body_actions.json` contains semantic `intents` plus
`expression_any` requirements, so availability is evaluated against VRM
capability reports.

### Motion budget & liveliness (config `motion_budget`, `liveliness`)

- `final_motion = liveliness x state_factor`, capped by the budget numbers
  (`max_head_angle 8.0 deg`, `max_eye_offset 0.5`, `max_body_drift 2.0 deg` -
  subtle by default).
- `liveliness` is a plain 0..1 scalar (default `0.7`).

### 2c - Speaking / listening behaviour

- **Speaking** - nods are EVENTS, not a walker. At each spoken sentence's audio
  start (`on_body` -> `face.note_speech_start(text)`), the GUI fires a small
  head nod (`director.nod(amp)`) on semantic `head.pitch`. Amplitude is scaled
  by arousal and liveliness (excited nods more, sad/calm less) and bumped by
  emphasis punctuation (`!`/`?`); it is capped by the head budget. A nod is
  dropped if one is already running or within `NOD_MIN_GAP` (1.5 s).
- **Listening** - the director autonomously fires a small slow nod every 3-7 s
  (`_next_listen_nod`) and eases a lean into semantic `body.pitch`. Both stay
  under `max_body_drift`.

### 2d - Organic motion

- **Min blink gap**: `BlinkController.MIN_GAP` (0.4 s) - double blinks and any
  rapid retriggers can never flutter closer than 0.4 s; a wink still suppresses
  blink only for its eye, and a closed blink reaches exactly `0.0`.
- **Breath pause**: the breath override occasionally holds at rest for a short
  window. Config `breath_pause_enabled` (default true, easy to disable),
  `breath_pause_every` `[40, 90]` s between pauses and `breath_pause_hold`
  `[1.0, 1.5]` s hold duration. An optional slow sigh (`_sigh_peak`) plays right
  after a long spoken reply when arousal is low.
- Sway/breath stay eased-noise walkers (not sine sums); double blink retained.

### 2e - Liveliness presets & behavior-director toggle

- **Liveliness** presets Still `0.0` / Calm `0.4` / Normal `0.7` / Lively `1.0`
  are checkable in the right-click menu/control panel. Selections are persisted
  to `pet_state.json` (`liveliness`) and restored at startup even when the
  saved window position is off-screen.
- **Behavior director: on/off** is checkable next to it, persisted the same way
  (`behavior_director` in `pet_state.json`); toggling calls
  `face.set_behavior_director()` to swap between the director and the legacy
  idle path. Config `behavior_director` remains the fallback default.

### Input wiring (app.py)

- Mood tags -> `behavior_state.mood_impulse(name)` at audio start (`on_body`).
- F9 hotkey wrapper -> `behavior_state.hotkey()`.
- Left-click/press -> `behavior_state.interact()`.
- Listening (user speaking) -> `bus.listening True/False` around
  `record_until_silence` in `_run_turn` -> `Pet.on_listening` ->
  `set_listening()`. No always-on mic monitor; stays neutral when unknown.
- Speaking (pet) -> the VRM renderer sets it each frame from speaker playback;
  sentence starts also trigger `note_speech_start` (nod) from `on_body`.

The removed Live2D preview tool is not part of the tree. Use
`tools/vrm_preview.py` for a standalone VRM renderer check.
