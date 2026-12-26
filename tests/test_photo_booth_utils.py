"""Step 22 Photo Booth pure helpers, crop/cover math and shared view math.

These modules have no DOM or three.js imports so the exact browser code can be
exercised in Node without launching Chromium.  Node is optional in this repo;
skip if it is not installed (the browser tests still cover the same code).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _run_node(script: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        f"Node assertions failed\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _import(relative: str) -> str:
    return json.dumps((ROOT / relative).as_uri())


def test_crop_cover_video_detection_and_clock():
    script = f"""
import assert from 'node:assert/strict';
import * as u from {_import('web/studio/photo_booth_utils.js')};

const approx = (a, b, eps = 1e-9, label = '') => {{
  assert.ok(Math.abs(a - b) <= eps, `${{label}} ${{a}} != ${{b}}`);
}};

assert.equal(u.aspectRatioForPreset('native'), null);
assert.equal(u.aspectRatioForPreset('square'), 1);
assert.equal(u.aspectRatioForPreset('portrait'), 3 / 4);
assert.equal(u.aspectRatioForPreset('widescreen'), 16 / 9);
assert.equal(u.aspectRatioForPreset('unknown'), null);
assert.equal(Object.keys(u.ASPECT_PRESETS).length, 4);
assert.equal(u.VIDEO_MAX_SECONDS, 15);

assert.deepEqual(u.sourceRectForAspect(1920, 1080, 1), {{
  sx: 420, sy: 0, sw: 1080, sh: 1080,
}});
assert.deepEqual(u.sourceRectForAspect(1920, 1080, 3 / 4), {{
  sx: 555, sy: 0, sw: 810, sh: 1080,
}});
// 1000x1000 to 16:9: crop height rounds to 563, centred to sy=218.
assert.deepEqual(u.sourceRectForAspect(1000, 1000, 16 / 9), {{
  sx: 0, sy: 218, sw: 1000, sh: 563,
}});
assert.deepEqual(u.sourceRectForAspect(1200, 600, 0), {{
  sx: 0, sy: 0, sw: 1200, sh: 600,
}});
assert.deepEqual(u.sourceRectForAspect(1200, 600, null), {{
  sx: 0, sy: 0, sw: 1200, sh: 600,
}});

const native = u.captureDimensions(1000, 800, 'native');
assert.equal(native.cropped, false);
assert.equal(native.width, 1000);
assert.equal(native.height, 800);
assert.deepEqual(native.crop, {{ sx: 0, sy: 0, sw: 1000, sh: 800 }});

const square = u.captureDimensions(1000, 800, 'square');
assert.equal(square.cropped, true);
assert.equal(square.width, 800);
assert.equal(square.height, 800);
assert.deepEqual(square.crop, {{ sx: 100, sy: 0, sw: 800, sh: 800 }});

const portrait = u.captureDimensions(1000, 800, 'portrait');
assert.equal(portrait.width, 600);
assert.equal(portrait.height, 800);
approx(portrait.width / portrait.height, 0.75, 1e-9, 'portrait ratio');
assert.deepEqual(portrait.crop, {{ sx: 200, sy: 0, sw: 600, sh: 800 }});

const wide = u.captureDimensions(1000, 800, 'widescreen');
assert.equal(wide.width, 1000);
assert.equal(wide.height, 563);
assert.deepEqual(wide.crop, {{ sx: 0, sy: 118, sw: 1000, sh: 563 }});
assert.ok(Math.abs(wide.width / wide.height - 16 / 9) < 0.01);

// CSS object-fit: cover placement.
const tall = u.coverRect(80, 60, 400, 400);
approx(tall.dh, 400, 1e-9, 'cover height');
approx(tall.dw, 80 * (400 / 60), 1e-9, 'cover width');
approx(tall.dx, (400 - 80 * (400 / 60)) / 2, 1e-9, 'cover dx');
approx(tall.dy, 0, 1e-9, 'cover dy');
const letterbox = u.coverRect(100, 100, 400, 200);
assert.deepEqual(letterbox, {{ dx: 0, dy: -100, dw: 400, dh: 400 }});

// Feature detection: missing APIs, codec preference/fallback, all unsupported.
const noCanvas = u.detectVideoSupport({{}});
assert.equal(noCanvas.supported, false);
assert.match(noCanvas.reason, /captureStream/);
const noRecorder = u.detectVideoSupport({{
  HTMLCanvasElement: {{ prototype: {{ captureStream() {{}} }} }},
}});
assert.equal(noRecorder.supported, false);
assert.match(noRecorder.reason, /MediaRecorder/);

class Vp8Only {{
  static isTypeSupported(mime) {{ return mime.includes('vp8'); }}
}}
const vp8 = u.detectVideoSupport({{
  HTMLCanvasElement: {{ prototype: {{ captureStream() {{}} }} }},
  MediaRecorder: Vp8Only,
}});
assert.equal(vp8.supported, true);
assert.match(vp8.mimeType, /vp8/);
assert.equal(vp8.reason, '');

class ThrowsThenVp9 {{
  static isTypeSupported(mime) {{
    if (mime.includes('vp9')) throw new Error('unknown codec');
    if (mime === 'video/webm') return true;
    return false;
  }}
}}
const fallback = u.detectVideoSupport({{
  HTMLCanvasElement: {{ prototype: {{ captureStream() {{}} }} }},
  MediaRecorder: ThrowsThenVp9,
}});
assert.equal(fallback.supported, true);
assert.equal(fallback.mimeType, 'video/webm');

class LegacyRecorder {{}}
const legacy = u.detectVideoSupport({{
  HTMLCanvasElement: {{ prototype: {{ captureStream() {{}} }} }},
  MediaRecorder: LegacyRecorder,
}});
assert.equal(legacy.supported, true);
assert.equal(legacy.mimeType, 'video/webm');

class NoCodecs {{ static isTypeSupported() {{ return false; }} }}
const none = u.detectVideoSupport({{
  HTMLCanvasElement: {{ prototype: {{ captureStream() {{}} }} }},
  MediaRecorder: NoCodecs,
}});
assert.equal(none.supported, false);
assert.match(none.reason, /WebM/);

assert.equal(u.formatClock(0), '0:00');
assert.equal(u.formatClock(5), '0:05');
assert.equal(u.formatClock(15), '0:15');
assert.equal(u.formatClock(65), '1:05');
assert.equal(u.recordingElapsedSeconds(1000, 6000), 5);
assert.equal(u.recordingElapsedSeconds(5000, 1000), 0);
assert.equal(u.recordingElapsedSeconds(0, 999999), 15);
assert.equal(u.clampVideoDuration(20), 15);
assert.equal(u.clampVideoDuration(-2), 0);
assert.equal(u.clampVideoDuration('not a number'), 0);
console.log('photo booth utils OK');
"""
    _run_node(script)


def test_shared_view_math_and_expression_conflicts():
    script = f"""
import assert from 'node:assert/strict';
import * as m from {_import('web/vrm/view_math.js')};
import * as c from {_import('web/vrm/expression_conflicts.js')};

const approx = (a, b, eps = 1e-9, label = '') => {{
  assert.ok(Math.abs(a - b) <= eps, `${{label}} ${{a}} != ${{b}}`);
}};

const d = m.DEFAULT_VIEW;
assert.deepEqual({{ ...d }}, {{
  yaw: 11, pitch: 3, zoom: 1, panX: 0, panY: 0, panZ: 0,
}});

const clamped = m.clampViewObject({{
  yaw: 190, pitch: 100, zoom: 10, panX: 1, panY: 0, panZ: 0,
}});
approx(clamped.yaw, -170, 1e-9, 'yaw wraps');
assert.equal(clamped.pitch, 80);
assert.equal(clamped.zoom, 2.2);
approx(clamped.panX, 0.4, 1e-9, 'pan vector clamp');
assert.equal(clamped.panY, 0);

const orbited = m.orbitView(d, 80, 20);
assert.equal(orbited.yaw, 51);
assert.equal(orbited.pitch, 13);
assert.equal(m.orbitView(d, 0, 1000).pitch, 80);
assert.equal(m.zoomView(d, 1).zoom, 0.9);
assert.equal(m.zoomView(d, 10000).zoom, 0.08);
assert.equal(m.zoomView(d, -10000).zoom, 2.2);

const units = 2 * Math.tan(38 * Math.PI / 360) / 500;
const panned = m.panView(d, 100, 0, 500, 38);
approx(panned.panX, -100 * units * Math.cos(11 * Math.PI / 180), 1e-12);
approx(panned.panZ, 100 * units * Math.sin(11 * Math.PI / 180), 1e-12);
assert.equal(panned.panY, 0);
const pannedUp = m.panView(d, 0, 50, 500, 38);
const dBasis = m.viewBasis(d);
assert.ok(pannedUp.panY > 0, 'upward pan moves camera target up');
approx(pannedUp.panX, 50 * units * dBasis.up.x, 1e-12);
approx(pannedUp.panY, 50 * units * dBasis.up.y, 1e-12);
approx(pannedUp.panZ, 50 * units * dBasis.up.z, 1e-12);

const basis = m.viewBasis({{ yaw: 33, pitch: -20 }});
const len = (v) => Math.hypot(v.x, v.y, v.z);
const dot = (a, b) => a.x * b.x + a.y * b.y + a.z * b.z;
approx(len(basis.direction), 1, 1e-12, 'direction unit');
approx(len(basis.right), 1, 1e-12, 'right unit');
approx(len(basis.up), 1, 1e-9, 'up unit');
approx(dot(basis.direction, basis.right), 0, 1e-12);
approx(dot(basis.direction, basis.up), 0, 1e-12);
approx(dot(basis.right, basis.up), 0, 1e-12);
approx(basis.direction.y, Math.sin(-20 * Math.PI / 180), 1e-12);

const tweened = m.tweenViewState(
  {{ ...d, yaw: 170, panX: 0 }},
  {{ ...d, yaw: -170, panX: 0.4 }},
  0.5,
);
approx(tweened.yaw, 180, 1e-9, 'shortest-angle yaw tween');
approx(tweened.panX, 0.2, 1e-9, 'linear pan tween');

const face = m.presetViewTarget('face', {{
  state: d,
  head: {{ x: 0, y: 1.6, z: 0.1 }},
  neck: {{ x: 0, y: 1.45, z: 0 }},
  center: {{ x: 0, y: 1, z: 0 }},
  baseDistance: 2.6,
  cameraAspect: 1.5,
  fovDeg: 30,
}});
const headSize = Math.hypot(0.1, 0.15);
const radius = Math.max(headSize * 1.25, 0.06);
const tanHalf = Math.tan(15 * Math.PI / 180);
const expectedZoom = Math.max(radius / tanHalf, radius / (tanHalf * 1.5)) * 1.15 / 2.6;
approx(face.zoom, expectedZoom, 1e-9, 'face zoom');
const faceBasis = m.viewBasis(d);
const faceOffset = {{ x: 0, y: 0.6 / 2.6, z: 0.1 / 2.6 }};
approx(face.panX, dot(faceOffset, faceBasis.right), 1e-9, 'face panX');
approx(face.panY, dot(faceOffset, faceBasis.up), 1e-9, 'face panY');
approx(face.panZ, dot(faceOffset, faceBasis.direction), 1e-9, 'face panZ');

const upper = m.presetViewTarget('upper_body', {{
  state: {{ ...d, yaw: 0, pitch: 0 }},
  head: {{ x: 0.1, y: 1.6, z: 0 }},
  hips: {{ x: 0, y: 1.0, z: 0 }},
  center: {{ x: 0, y: 1, z: 0 }},
  baseDistance: 2.0,
  cameraAspect: 1.0,
  fovDeg: 38,
}});
const span = Math.hypot(0.1, 0.6);
const upperRadius = span * 0.75;
const upperZoom = (upperRadius / Math.tan(19 * Math.PI / 180) * 1.15) / 2.0;
approx(upper.zoom, upperZoom, 1e-9, 'upper body fit');
// Reconstruct the world target from framing-unit pan values: midpoint(head, hips).
const upperBasis = m.viewBasis({{ ...d, yaw: 0, pitch: 0 }});
const upperX = (upper.panX * upperBasis.right.x + upper.panY * upperBasis.up.x + upper.panZ * upperBasis.direction.x) * 2.0;
const upperY = (upper.panX * upperBasis.right.y + upper.panY * upperBasis.up.y + upper.panZ * upperBasis.direction.y) * 2.0;
approx(upperX, 0.05, 1e-9, 'upper body target x');
approx(upperY, 0.3, 1e-9, 'upper body target y');

const hands = m.presetViewTarget('hands', {{
  state: {{ ...d, yaw: 0, pitch: 0 }},
  leftHand: {{ x: -0.3, y: 1.1, z: 0.1 }},
  rightHand: {{ x: 0.3, y: 1.1, z: 0.1 }},
  center: {{ x: 0, y: 1, z: 0 }},
  baseDistance: 2.0,
  cameraAspect: 1.0,
  fovDeg: 38,
}});
assert.equal(hands.panX * 2, 0);
approx(hands.panY * 2, 0.1, 1e-9, 'hands target y');
approx(hands.panZ * 2, 0.1, 1e-9, 'hands target z');
assert.ok(hands.zoom < 1, 'hands preset zooms in');

const fallback = m.presetViewTarget('full_body', {{
  state: d,
  center: {{ x: 0, y: 1, z: 0 }},
  baseDistance: 2.6,
  cameraAspect: 1.5,
  fovDeg: 30,
}});
assert.deepEqual(fallback, {{ ...d }});

// Shared expression conflict measurement / override normalization.
const mkAttr = (vec) => ({{
  count: 1,
  getX: () => vec[0],
  getY: () => vec[1],
  getZ: () => vec[2],
}});
const mesh = {{
  uuid: 'mesh-1',
  geometry: {{
    morphAttributes: {{
      position: [mkAttr([1, 0, 0]), mkAttr([0, 1, 0]), mkAttr([1, 1, 0])],
    }},
  }},
}};
const expressions = [
  {{ expressionName: 'blink', binds: [{{ index: 0, weight: 1, primitives: [mesh] }}],
     overrideBlink: 'block', overrideMouth: 'block' }},
  {{ expressionName: 'aa', binds: [{{ index: 1, weight: 1, primitives: [mesh] }}],
     overrideBlink: 'none', overrideMouth: 'none' }},
  {{ expressionName: 'happy', binds: [{{ index: 2, weight: 1, primitives: [mesh] }}],
     overrideBlink: 'block', overrideMouth: 'block' }},
  {{ expressionName: 'sad', binds: [{{ index: 2, weight: 1, primitives: [mesh] }}],
     overrideBlink: 'none', overrideMouth: 'block' }},
  {{ expressionName: 'love', binds: [{{ index: 2, weight: 1, primitives: [mesh] }}],
     overrideBlink: 'none', overrideMouth: 'none', overrideLookAt: 'block' }},
];
const manager = {{
  expressions,
  getExpression: (name) => expressions.find((e) => e.expressionName === name) || null,
}};
const vrm = {{ expressionManager: manager }};
const conflicts = c.measureExpressionConflicts(vrm);
assert.deepEqual(conflicts.happy, {{ eye: 1, mouth: 1 }});
assert.deepEqual(conflicts.sad, {{ eye: 1, mouth: 1 }});
assert.deepEqual(conflicts.blink, {{ eye: 1, mouth: 0 }});
assert.deepEqual(conflicts.aa, {{ eye: 0, mouth: 1 }});

const normalized = c.normalizeExpressionOverrides(vrm);
assert.equal(normalized.normalized, 2);
assert.deepEqual(normalized.expressions, ['happy', 'sad']);
assert.equal(expressions[0].overrideBlink, 'block', 'protected blink untouched');
assert.equal(expressions[2].overrideBlink, 'none');
assert.equal(expressions[2].overrideMouth, 'none');
assert.equal(expressions[3].overrideBlink, 'none');
assert.equal(expressions[3].overrideMouth, 'none');
assert.equal(expressions[4].overrideLookAt, 'block', 'lookAt untouched');
assert.equal(c.normalizeExpressionOverrides({{}}).normalized, 0);
console.log('shared view math + conflicts OK');
"""
    _run_node(script)
