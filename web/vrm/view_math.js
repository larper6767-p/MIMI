// Pure numeric view state shared by the main VRM page and the Studio Photo
// Booth.  No three.js import here so the same rules can be tested in Node and
// applied to any camera.  Angles are degrees; pan values are framing units
// (multiples of the calibrated full-body base distance).

export const DEFAULT_VIEW = Object.freeze({
  yaw: 11,
  pitch: 3,
  zoom: 1,
  panX: 0,
  panY: 0,
  panZ: 0,
});

export const VIEW_PITCH_LIMIT = 80.0;
export const VIEW_ZOOM_MIN = 0.08;
export const VIEW_ZOOM_MAX = 2.2;
export const VIEW_PAN_LIMIT = 0.4;
export const VIEW_TWEEN_MS = 320;
export const VIEW_ORBIT_SENSITIVITY = 0.5;
export const VIEW_ZOOM_STEP = 0.9;

export function clampNumber(value, lo, hi) {
  return value < lo ? lo : value > hi ? hi : value;
}

export function wrapDegrees(value) {
  return ((value + 180) % 360 + 360) % 360 - 180;
}

export function lerpAngle(from, to, t) {
  const delta = wrapDegrees(to - from);
  return from + delta * t;
}

export function clampViewObject(state) {
  const next = { ...state };
  if (Number.isFinite(Number(next.yaw))) {
    next.yaw = wrapDegrees(Number(next.yaw));
  }
  if (Number.isFinite(Number(next.pitch))) {
    next.pitch = clampNumber(Number(next.pitch), -VIEW_PITCH_LIMIT, VIEW_PITCH_LIMIT);
  }
  const zoom = Number(next.zoom);
  next.zoom = Number.isNaN(zoom)
    ? 1
    : clampNumber(zoom, VIEW_ZOOM_MIN, VIEW_ZOOM_MAX);
  const panX = Number(next.panX) || 0;
  const panY = Number(next.panY) || 0;
  const panZ = Number(next.panZ) || 0;
  const length = Math.hypot(panX, panY, panZ);
  const scale = length > VIEW_PAN_LIMIT ? VIEW_PAN_LIMIT / length : 1;
  next.panX = panX * scale;
  next.panY = panY * scale;
  next.panZ = panZ * scale;
  return next;
}

export function viewBasis(state) {
  const yaw = (Number(state.yaw) || 0) * Math.PI / 180;
  const pitch = (Number(state.pitch) || 0) * Math.PI / 180;
  const cosPitch = Math.cos(pitch);
  const direction = {
    x: Math.sin(yaw) * cosPitch,
    y: Math.sin(pitch),
    z: Math.cos(yaw) * cosPitch,
  };
  const right = {
    x: Math.cos(yaw),
    y: 0,
    z: -Math.sin(yaw),
  };
  // up = direction x right (same order as avatar.js's viewUp.crossVectors).
  const up = {
    x: direction.y * right.z - direction.z * right.y,
    y: direction.z * right.x - direction.x * right.z,
    z: direction.x * right.y - direction.y * right.x,
  };
  const length = Math.hypot(up.x, up.y, up.z) || 1;
  up.x /= length;
  up.y /= length;
  up.z /= length;
  return { direction, right, up };
}

export function orbitView(state, dxPixels, dyPixels) {
  const dx = Number(dxPixels) || 0;
  const dy = Number(dyPixels) || 0;
  return clampViewObject({
    ...state,
    yaw: (Number(state.yaw) || 0) + dx * VIEW_ORBIT_SENSITIVITY,
    pitch: (Number(state.pitch) || 0) + dy * VIEW_ORBIT_SENSITIVITY,
  });
}

export function zoomView(state, steps) {
  const stepCount = Number(steps) || 0;
  return clampViewObject({
    ...state,
    zoom: (Number(state.zoom) || 1) * Math.pow(VIEW_ZOOM_STEP, stepCount),
  });
}

export function panView(state, dxPixels, dyPixels, viewportHeight, fovDeg = 38) {
  const height = Math.max(Number.isFinite(Number(viewportHeight)) ? Number(viewportHeight) : 1, 1);
  const fov = Number.isFinite(Number(fovDeg)) ? Number(fovDeg) : 38;
  const units = 2 * (Number(state.zoom) || 1) * Math.tan(fov * Math.PI / 360) / height;
  const x = (Number(dxPixels) || 0) * units;
  const y = (Number(dyPixels) || 0) * units;
  const basis = viewBasis(state);
  return clampViewObject({
    ...state,
    panX: (Number(state.panX) || 0) - x * basis.right.x + y * basis.up.x,
    panY: (Number(state.panY) || 0) - x * basis.right.y + y * basis.up.y,
    panZ: (Number(state.panZ) || 0) - x * basis.right.z + y * basis.up.z,
  });
}

export function tweenViewState(from, to, t) {
  const k = Math.min(1, Math.max(0, Number(t) || 0));
  return {
    ...from,
    yaw: lerpAngle(Number(from.yaw) || 0, Number(to.yaw) || 0, k),
    pitch: (Number(from.pitch) || 0) + ((Number(to.pitch) || 0) - (Number(from.pitch) || 0)) * k,
    zoom: (Number(from.zoom) || 1) + ((Number(to.zoom) || 1) - (Number(from.zoom) || 1)) * k,
    panX: (Number(from.panX) || 0) + ((Number(to.panX) || 0) - (Number(from.panX) || 0)) * k,
    panY: (Number(from.panY) || 0) + ((Number(to.panY) || 0) - (Number(from.panY) || 0)) * k,
    panZ: (Number(from.panZ) || 0) + ((Number(to.panZ) || 0) - (Number(from.panZ) || 0)) * k,
  };
}

function pointOf(value) {
  if (!value) return null;
  const x = Number(value.x);
  const y = Number(value.y);
  const z = Number(value.z);
  if (![x, y, z].every(Number.isFinite)) return null;
  return { x, y, z };
}

function midpoint(a, b) {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, z: (a.z + b.z) / 2 };
}

function distance(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z);
}

// Shared implementation of avatar.js applyViewPreset().  The caller supplies
// world-space bone positions (or null when a model lacks that bone) and the
// calibrated framing centre / base distance.
export function presetViewTarget(name, options = {}) {
  const state = clampViewObject({ ...DEFAULT_VIEW, ...options.state });
  const center = pointOf(options.center) || { x: 0, y: 1, z: 0 };
  const baseDistance = Math.max(Number(options.baseDistance) || 0, 1e-6);
  const head = pointOf(options.head);
  const neck = pointOf(options.neck);
  const hips = pointOf(options.hips);
  const leftHand = pointOf(options.leftHand);
  const rightHand = pointOf(options.rightHand);

  let target = { ...center };
  let radius = 0.0;
  if (name === 'upper_body' && head && hips) {
    target = midpoint(head, hips);
    radius = distance(head, hips) * 0.75;
  } else if (name === 'face' && head) {
    target = { ...head };
    const headSize = neck ? distance(head, neck) : 0.11;
    radius = Math.max(headSize * 1.25, 0.06);
  } else if (name === 'hands' && (leftHand || rightHand)) {
    if (leftHand && rightHand) {
      target = midpoint(leftHand, rightHand);
      radius = Math.max(distance(leftHand, rightHand) * 0.7, 0.12);
    } else {
      target = { ...(leftHand || rightHand) };
      radius = 0.14;
    }
  }

  const fovDeg = Number.isFinite(Number(options.fovDeg)) ? Number(options.fovDeg) : 38;
  const tanHalf = Math.max(Math.tan(fovDeg * Math.PI / 360), 1e-3);
  const aspect = Math.max(Number(options.cameraAspect) || 1, 0.01);
  let zoom = 1.0;
  if (radius > 0) {
    const fitHeight = radius / tanHalf;
    const fitWidth = radius / (tanHalf * aspect);
    zoom = (Math.max(fitHeight, fitWidth) * 1.15) / baseDistance;
  }
  const basis = viewBasis(state);
  const ox = (target.x - center.x) / baseDistance;
  const oy = (target.y - center.y) / baseDistance;
  const oz = (target.z - center.z) / baseDistance;
  return clampViewObject({
    yaw: state.yaw,
    pitch: state.pitch,
    zoom,
    panX: ox * basis.right.x + oy * basis.right.y + oz * basis.right.z,
    panY: ox * basis.up.x + oy * basis.up.y + oz * basis.up.z,
    panZ: ox * basis.direction.x + oy * basis.direction.y + oz * basis.direction.z,
  });
}
