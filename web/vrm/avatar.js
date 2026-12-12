/*
 * VRM web renderer.
 *
 * The page has no Evelyn logic: it loads a VRM, frames it, updates three-vrm,
 * and speaks the JSON protocol over QWebChannel.  Step 12 maps semantic
 * intents to normalized-bone/lookAt/expression offsets in Python; this file
 * applies that absolute pose on top of the configured rest pose every frame,
 * before vrm.update(dt).  Step 12b animates that stream at the configured FPS
 * and reports the projected model bounds for diagnostics.  Mood mapping is
 * owned by Python (config/vrm_moods.json); the page only applies the resulting
 * expression weights.  Step 15 calibrates framing from the humanoid head/hips
 * bones and raycasts clicks onto the nearest bone's touch zone.
 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import {
  VRMAnimationLoaderPlugin,
  createVRMAnimationClip,
} from '@pixiv/three-vrm-animation';

const canvas = document.getElementById('vrm-canvas');
const pageParams = new URLSearchParams(window.location.search);
const configuredPixelRatio = Number(pageParams.get('pixel_ratio'));
const pixelRatio = Number.isFinite(configuredPixelRatio) && configuredPixelRatio > 0
  ? Math.min(configuredPixelRatio, 3)
  : Math.min(window.devicePixelRatio || 1, 1.5);
const antialias = pageParams.get('antialias') !== '0';
const pendingEvents = [];
let bridge = null;
let renderer = null;
let rendererError = null;
let vrm = null;
let modelUrl = null;
let targetFps = 60;
let lastRenderAt = 0;
let frames = 0;
let lastInfoAt = performance.now();
let lastFrameAt = performance.now();
let restPose = {};
let intentPose = emptyIntentPose();
let activeIntentExpressions = new Set();
let autoBlinkEnabled = true;
let calibrationState = null;
let lastHit = null;
let loadingModel = false;
let loadGeneration = 0;
let lastViewChangeAt = 0;
let pendingProbe = null;
let probeTimer = 0;
const PROBE_DEBOUNCE_MS = 120;

// Step 16: VRMA clips.  Clip data is model-independent and cached by name;
// AnimationActions/Mixers are rebuilt for each loaded model.
let animationMixer = null;
let activeClipAction = null;
let activeClipName = '';
let clipFadeTimer = 0;
const clipAnimations = new Map();
const clipLoads = new Map();
// Cached world-space bounds.  SkinnedMesh.computeBoundingBox() CPU-skins every
// vertex, so it runs only once per load/rest-pose change; orbit/resize merely
// re-project the cached corners.
let modelBoundsCache = new THREE.Box3();

// Step 15b performance counters.  Disabled by default; toggled by the tray's
// View > Show performance action or EVELYN_VRM_PERF=1.  Counters are flushed
// once a second as a compact `perf` event and as a console line.
let perfEnabled = false;
let perfGlInfo = null;
let perfWindow = emptyPerfWindow();

function emptyPerfWindow() {
  return {
    started: performance.now(),
    frames: 0,
    applyMs: 0,
    updateMs: 0,
    renderMs: 0,
    boundsCalls: 0,
    boundsMs: 0,
    boundsRecomputes: 0,
    raycastCalls: 0,
    raycastMs: 0,
    commands: {},
    longTasks: 0,
    maxLongTaskMs: 0,
  };
}

if (typeof PerformanceObserver !== 'undefined') {
  try {
    new PerformanceObserver((list) => {
      if (!perfEnabled) return;
      for (const entry of list.getEntries()) {
        perfWindow.longTasks += 1;
        perfWindow.maxLongTaskMs = Math.max(
          perfWindow.maxLongTaskMs, entry.duration
        );
      }
    }).observe({ entryTypes: ['longtask'] });
  } catch (err) {
    console.debug('[vrm] long-task observer unavailable', err);
  }
}

function perfInitGl() {
  if (perfGlInfo || !renderer) return;
  try {
    const gl = renderer.getContext();
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    perfGlInfo = {
      renderer: ext
        ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL))
        : String(gl.getParameter(gl.RENDERER)),
      vendor: ext
        ? String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL))
        : String(gl.getParameter(gl.VENDOR)),
      dpr: window.devicePixelRatio,
      canvas_css: [canvas.clientWidth, canvas.clientHeight],
      canvas_px: [canvas.width, canvas.height],
    };
  } catch (err) {
    perfGlInfo = { error: String(err && err.message ? err.message : err) };
  }
}

function perfLog(kind, data) {
  if (!perfEnabled) return;
  console.log('[vrm-perf]', kind, JSON.stringify(data));
  sendEvent('perf', { name: kind, data });
}

function perfCountCommand(type) {
  if (!perfEnabled) return;
  perfWindow.commands[type] = (perfWindow.commands[type] || 0) + 1;
}

function perfFlush(now) {
  if (!perfEnabled) return;
  perfInitGl();
  const windowMs = Math.max(now - perfWindow.started, 1);
  const frames = Math.max(perfWindow.frames, 1);
  const commands = {};
  for (const [type, count] of Object.entries(perfWindow.commands)) {
    commands[type] = +(count * 1000 / windowMs).toFixed(2);
  }
  const summary = {
    fps: +(perfWindow.frames * 1000 / windowMs).toFixed(2),
    frames: perfWindow.frames,
    apply_pose_ms: +(perfWindow.applyMs / frames).toFixed(3),
    vrm_update_ms: +(perfWindow.updateMs / frames).toFixed(3),
    render_ms: +(perfWindow.renderMs / frames).toFixed(3),
    bounds_calls: perfWindow.boundsCalls,
    bounds_ms: +perfWindow.boundsMs.toFixed(3),
    bounds_recomputes: perfWindow.boundsRecomputes,
    raycast_calls: perfWindow.raycastCalls,
    raycast_ms: +perfWindow.raycastMs.toFixed(3),
    commands_per_s: commands,
    long_tasks: perfWindow.longTasks,
    max_long_task_ms: +perfWindow.maxLongTaskMs.toFixed(2),
    dpr: window.devicePixelRatio,
    canvas_css: [canvas.clientWidth, canvas.clientHeight],
    canvas_px: [canvas.width, canvas.height],
    gl_renderer: perfGlInfo ? perfGlInfo.renderer : '',
  };
  window.vrmPerfLatest = summary;
  perfLog('frame', summary);
  perfWindow = emptyPerfWindow();
  perfWindow.started = now;
}

function emptyIntentPose() {
  return {
    bones: {},
    look_at: { yaw: 0, pitch: 0 },
    expressions: {},
    auto_blink: true,
  };
}

function sendEvent(type, payload = {}) {
  const text = JSON.stringify({ type, ...payload });
  if (bridge && typeof bridge.receive === 'function') {
    bridge.receive(text);
  } else {
    pendingEvents.push(text);
    console.log('[vrm]', text);
  }
}

function reportError(message, detail = '') {
  console.error('[vrm]', message, detail);
  sendEvent('error', { message: String(message), detail: String(detail) });
}

function flushPendingEvents() {
  if (!bridge) return;
  const pending = pendingEvents.splice(0);
  for (const text of pending) {
    if (typeof bridge.receive === 'function') bridge.receive(text);
  }
}

window.addEventListener('error', (event) => {
  if (!event || !event.message) return;
  reportError('Unhandled page error.', event.message);
});
window.addEventListener('unhandledrejection', (event) => {
  const reason = event.reason && event.reason.message
    ? event.reason.message
    : String(event.reason || '');
  reportError('Unhandled promise rejection.', reason);
});

const scene = new THREE.Scene();
scene.background = null;

// Orbit view: yaw 0 = front, positive yaw moves the camera toward her left.
const viewState = { yaw: 11, pitch: 3, zoom: 1 };
const modelCenter = new THREE.Vector3(0, 1.0, 0);
let baseDistance = 2.6;

const camera = new THREE.PerspectiveCamera(38, 1, 0.05, 100);
camera.position.set(0, 1.35, 2.6);
camera.lookAt(0, 1.0, 0);
const raycaster = new THREE.Raycaster();
const rayNdc = new THREE.Vector2();
const boneScratch = new THREE.Vector3();

try {
  renderer = new THREE.WebGLRenderer({
    canvas,
    alpha: true,
    antialias,
    premultipliedAlpha: true,
  });
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setPixelRatio(pixelRatio);
} catch (err) {
  rendererError = err;
  reportError('WebGL is unavailable; cannot render the VRM.', err.message || String(err));
}

// Lower ambient so MToon's toon ramp and shading are visible; the key light
// comes from the upper-left-front (viewer's left = -X) and a rim light
// separates her from the transparent background.
scene.add(new THREE.HemisphereLight(0xffffff, 0x555566, 0.9));
const keyLight = new THREE.DirectionalLight(0xffffff, 3.0);
keyLight.position.set(-2.2, 3.5, 3.0);
scene.add(keyLight);
const fillLight = new THREE.DirectionalLight(0xffffff, 0.45);
fillLight.position.set(2.0, 1.2, 1.0);
scene.add(fillLight);
const rimLight = new THREE.DirectionalLight(0xffffff, 1.4);
rimLight.position.set(1.5, 2.2, -3.0);
scene.add(rimLight);

const loader = new GLTFLoader();
loader.register((parser) => new VRMLoaderPlugin(parser));
loader.register((parser) => new VRMAnimationLoaderPlugin(parser));

let pendingSize = null;
let sizeTimer = 0;
const SIZE_DEBOUNCE_MS = 60;

function applyRendererSize() {
  if (!pendingSize) return;
  const { w, h } = pendingSize;
  pendingSize = null;
  if (renderer) renderer.setSize(w, h, false);
}

function sizeRenderer(width, height, immediate = false) {
  const w = Math.max(1, Math.floor(width));
  const h = Math.max(1, Math.floor(height));
  // Keep the camera responsive, but do not reallocate the WebGL drawing
  // buffer on every resize event: CSS-stretch the existing canvas until the
  // drag pauses for one trailing frame.
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  canvas.style.width = `${w}px`;
  canvas.style.height = `${h}px`;
  pendingSize = { w, h };
  if (sizeTimer) clearTimeout(sizeTimer);
  if (immediate) {
    sizeTimer = 0;
    applyRendererSize();
  } else {
    sizeTimer = window.setTimeout(() => {
      sizeTimer = 0;
      applyRendererSize();
    }, SIZE_DEBOUNCE_MS);
  }
}

const ZONE_BONES = {
  head: 'head',
  leftEye: 'head',
  rightEye: 'head',
  jaw: 'face',
  neck: 'face',
  upperChest: 'face',
  chest: 'face',
  spine: 'face',
  hips: 'face',
  leftShoulder: 'shoulders',
  rightShoulder: 'shoulders',
  leftUpperArm: 'shoulders',
  rightUpperArm: 'shoulders',
  leftLowerArm: 'shoulders',
  rightLowerArm: 'shoulders',
  leftHand: 'shoulders',
  rightHand: 'shoulders',
};

function boneWorldPosition(model, name) {
  if (!model || !model.humanoid
      || typeof model.humanoid.getNormalizedBoneNode !== 'function') {
    return null;
  }
  const node = model.humanoid.getNormalizedBoneNode(name);
  if (!node) return null;
  model.scene.updateMatrixWorld(true);
  return node.getWorldPosition(new THREE.Vector3());
}

function savedFraming(calibration) {
  const framing = calibration && calibration.framing;
  if (!framing || typeof framing !== 'object') return null;
  const values = {
    top: Number(framing.top),
    bottom: Number(framing.bottom),
    center_x: Number(framing.center_x),
    center_z: Number(framing.center_z),
  };
  for (const value of Object.values(values)) {
    if (!Number.isFinite(value)) return null;
  }
  if (values.top <= values.bottom) return null;
  return values;
}

function computeFraming(model, calibration = calibrationState, box = null) {
  const bounds = box || modelWorldBounds(model);
  if (bounds.isEmpty()) {
    reportError('The loaded model has no visible bounds.');
    return null;
  }

  const size = bounds.getSize(new THREE.Vector3());
  const boundsCenter = bounds.getCenter(new THREE.Vector3());
  const head = boneWorldPosition(model, 'head');
  const hips = boneWorldPosition(model, 'hips');
  const saved = savedFraming(calibration);

  let top;
  let bottom;
  let centerX;
  let centerZ;
  if (saved) {
    top = saved.top;
    bottom = saved.bottom;
    centerX = saved.center_x;
    centerZ = saved.center_z;
  } else if (head && hips && Number.isFinite(head.y) && Number.isFinite(hips.y)
      && head.y > hips.y) {
    // Auto-calibration from the humanoid head/hips bones.  The head-to-hips
    // distance is a stable body-scale measure; use it to include the feet and
    // a little headroom even when the rest pose/tracking changes the arms.
    const torso = head.y - hips.y;
    top = head.y + torso * 0.18;
    bottom = hips.y - torso * 1.85;
    centerX = boundsCenter.x;
    centerZ = boundsCenter.z;
  } else {
    top = bounds.max.y;
    bottom = bounds.min.y;
    centerX = boundsCenter.x;
    centerZ = boundsCenter.z;
  }

  const verticalSpan = Math.max(top - bottom, size.y * 0.7, 0.1);
  const horizontalSpan = Math.max(size.x, size.z, verticalSpan * 0.5);
  const fov = THREE.MathUtils.degToRad(camera.fov);
  // Account for depth as well as width: at a 3/4 view the silhouette uses
  // both X and Z extents.
  const fitHeight = (verticalSpan * 0.56) / Math.tan(fov / 2);
  const fitWidth = (horizontalSpan * 0.58) /
    (Math.tan(fov / 2) * Math.max(camera.aspect, 0.01));
  const distance = Math.max(fitHeight, fitWidth, 1.0) * 1.35;
  return {
    calibration: {
      height: size.y,
      head_y: head ? head.y : null,
      hips_y: hips ? hips.y : null,
      framing: {
        top,
        bottom,
        center_x: centerX,
        center_z: centerZ,
        base_distance: distance,
      },
      zone_bones: { ...ZONE_BONES },
    },
    center: new THREE.Vector3(centerX, (top + bottom) / 2, centerZ),
    distance,
  };
}

function frameModel(model, calibration = calibrationState) {
  const result = computeFraming(model, calibration);
  if (!result) return null;
  calibrationState = result.calibration;
  baseDistance = result.distance;
  modelCenter.copy(result.center);
  applyView();
  return calibrationState;
}

function applyView() {
  const yaw = THREE.MathUtils.degToRad(viewState.yaw);
  const pitch = THREE.MathUtils.degToRad(viewState.pitch);
  const cosPitch = Math.cos(pitch);
  const direction = new THREE.Vector3(
    Math.sin(yaw) * cosPitch,
    Math.sin(pitch),
    Math.cos(yaw) * cosPitch,
  );
  const distance = baseDistance * viewState.zoom;
  camera.position.copy(modelCenter).addScaledVector(direction, distance);
  camera.up.set(0, 1, 0);
  camera.lookAt(modelCenter);
  camera.near = Math.max(distance / 100.0, 0.01);
  camera.far = Math.max(distance * 10.0, 10.0);
  camera.updateProjectionMatrix();
}

function setView(yaw, pitch, zoom) {
  const wrap = (value) => ((value + 180) % 360 + 360) % 360 - 180;
  const nextYaw = Number(yaw);
  const nextPitch = Number(pitch);
  const nextZoom = Number(zoom);
  if (Number.isFinite(nextYaw)) viewState.yaw = wrap(nextYaw);
  if (Number.isFinite(nextPitch)) {
    viewState.pitch = Math.max(-35, Math.min(50, nextPitch));
  }
  if (Number.isFinite(nextZoom)) {
    viewState.zoom = Math.max(0.45, Math.min(2.2, nextZoom));
  }
  lastViewChangeAt = performance.now();
  if (vrm) applyView();
}

const PRESET_EXPRESSIONS = new Set([
  'happy', 'angry', 'sad', 'relaxed', 'surprised',
  'aa', 'ih', 'ou', 'ee', 'oh',
  'blink', 'blinkLeft', 'blinkRight',
  'lookUp', 'lookDown', 'lookLeft', 'lookRight',
  'neutral',
]);

function licenseSummary(meta) {
  const authors = Array.isArray(meta.authors)
    ? meta.authors.map((author) => String(author))
    : [];
  const violent = Boolean(meta.allowExcessivelyViolentUsage);
  const sexual = Boolean(meta.allowExcessivelySexualUsage);
  return {
    author: authors.join(', '),
    authors,
    commercialUsage: String(meta.commercialUsage || ''),
    allowRedistribution: Boolean(meta.allowRedistribution),
    modification: String(meta.modification || ''),
    creditNotation: String(meta.creditNotation || ''),
    violent,
    sexual,
    allowExcessivelyViolentUsage: violent,
    allowExcessivelySexualUsage: sexual,
    avatarPermission: String(meta.avatarPermission || ''),
    licenseUrl: String(meta.licenseUrl || ''),
  };
}

function materialSummary(model) {
  let mtoon = 0;
  const other = new Set();
  model.scene.traverse((object) => {
    if (!object.isMesh || !object.material) return;
    const materials = Array.isArray(object.material)
      ? object.material
      : [object.material];
    for (const material of materials) {
      if (material && material.isMToonMaterial) mtoon += 1;
      else if (material) other.add(String(material.type || 'unknown'));
    }
  });
  const summary = { mtoon, other: [...other].sort() };
  console.log('[vrm] materials:', JSON.stringify(summary));
  return summary;
}

function modelCapabilities(model) {
  const humanoid = model.humanoid;
  const bones = humanoid && humanoid.humanBones
    ? Object.keys(humanoid.humanBones)
    : [];
  const expressions = model.expressionManager
    ? model.expressionManager.expressions.map((e) => e.expressionName)
    : [];
  const meta = model.meta || {};
  const spring = model.springBoneManager;
  let springBoneCount = 0;
  if (spring && spring.joints && typeof spring.joints.size === 'number') {
    springBoneCount = spring.joints.size;
  } else if (spring && spring._joints && typeof spring._joints.size === 'number') {
    springBoneCount = spring._joints.size;
  }

  let height = 0.0;
  model.scene.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(model.scene);
  if (!box.isEmpty()) height = box.getSize(new THREE.Vector3()).y;

  const vrmVersion = String(meta.metaVersion || '');
  const license = licenseSummary(meta);
  console.log('[vrm] licence:', JSON.stringify(license));
  return {
    vrmVersion,
    // Kept for the Step 10/11 payload shape and older readers.
    metaVersion: vrmVersion,
    title: String(meta.title || meta.name || ''),
    humanoidBones: bones,
    expressions,
    presetExpressions: expressions.filter((name) => PRESET_EXPRESSIONS.has(name)),
    customExpressions: expressions.filter((name) => !PRESET_EXPRESSIONS.has(name)),
    hasLookAt: Boolean(model.lookAt),
    springBoneCount,
    height,
    license,
    materials: materialSummary(model),
  };
}

function computePreciseModelBounds(model) {
  // SkinnedMesh.geometry.boundingBox is the bind pose, so Box3.setFromObject
  // would report stale T-pose arms after the rest pose is applied.  Recompute
  // each skinned mesh from its current bone matrices instead.  This is the
  // expensive path: callers must cache the result.
  const box = new THREE.Box3();
  if (!model || !model.scene) return box;
  model.scene.updateMatrixWorld(true);
  model.scene.traverse((object) => {
    if (!object.visible) return;
    if (object.isSkinnedMesh) {
      object.skeleton.update();
      object.computeBoundingBox();
      if (object.boundingBox && !object.boundingBox.isEmpty()) {
        box.union(object.boundingBox.clone().applyMatrix4(object.matrixWorld));
      }
    } else if (object.isMesh && object.geometry) {
      if (!object.geometry.boundingBox) object.geometry.computeBoundingBox();
      if (object.geometry.boundingBox) {
        box.union(
          object.geometry.boundingBox.clone().applyMatrix4(object.matrixWorld)
        );
      }
    }
  });
  return box;
}

function boneBasedBounds(model) {
  const box = new THREE.Box3();
  if (!model || !model.scene) return box;
  model.scene.updateMatrixWorld(true);
  const humanoid = model.humanoid;
  if (!humanoid || !humanoid.humanBones) {
    return new THREE.Box3().setFromObject(model.scene);
  }
  const point = new THREE.Vector3();
  for (const entry of Object.values(humanoid.humanBones)) {
    const node = entry && entry.node;
    if (!node || typeof node.getWorldPosition !== 'function') continue;
    node.getWorldPosition(point);
    box.expandByPoint(point);
  }
  if (!box.isEmpty()) {
    const size = box.getSize(new THREE.Vector3());
    const pad = Math.max(size.y * 0.08, 0.03);
    box.expandByScalar(pad);
  }
  return box;
}

function refreshModelBounds(model = vrm, precise = false) {
  if (perfEnabled) perfWindow.boundsRecomputes += 1;
  if (!model) {
    modelBoundsCache = new THREE.Box3();
    return modelBoundsCache;
  }
  modelBoundsCache = precise
    ? computePreciseModelBounds(model)
    : boneBasedBounds(model);
  return modelBoundsCache;
}

function modelWorldBounds(model = vrm) {
  if (model === vrm && !modelBoundsCache.isEmpty()) return modelBoundsCache;
  // Never fall back to the per-vertex skinning path here: this function is on
  // the per-frame hit-test/bounds path.  A bone-derived box is cheap and good
  // enough until the next load/rest-pose refresh.
  return boneBasedBounds(model);
}

function modelScreenBounds() {
  const perfStart = perfEnabled ? performance.now() : 0;
  if (perfEnabled) perfWindow.boundsCalls += 1;
  if (!vrm || !renderer) {
    if (perfEnabled) perfWindow.boundsMs += performance.now() - perfStart;
    return null;
  }
  const box = modelWorldBounds();
  if (box.isEmpty()) {
    if (perfEnabled) perfWindow.boundsMs += performance.now() - perfStart;
    return null;
  }
  camera.updateMatrixWorld(true);

  const min = box.min;
  const max = box.max;
  const corners = [];
  for (const x of [min.x, max.x]) {
    for (const y of [min.y, max.y]) {
      for (const z of [min.z, max.z]) {
        corners.push(new THREE.Vector3(x, y, z));
      }
    }
  }

  const width = Math.max(1, window.innerWidth);
  const height = Math.max(1, window.innerHeight);
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const corner of corners) {
    corner.project(camera);
    const px = (corner.x * 0.5 + 0.5) * width;
    const py = (-corner.y * 0.5 + 0.5) * height;
    x0 = Math.min(x0, px);
    y0 = Math.min(y0, py);
    x1 = Math.max(x1, px);
    y1 = Math.max(y1, py);
  }

  // Clamp to the page viewport; hit_test works in widget-local pixels.
  x0 = Math.max(0, Math.min(width, x0));
  y0 = Math.max(0, Math.min(height, y0));
  x1 = Math.max(0, Math.min(width, x1));
  y1 = Math.max(0, Math.min(height, y1));
  if (x1 <= x0 || y1 <= y0) {
    if (perfEnabled) perfWindow.boundsMs += performance.now() - perfStart;
    return null;
  }
  if (perfEnabled) perfWindow.boundsMs += performance.now() - perfStart;
  return { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
}

function reportModelBounds() {
  const bounds = modelScreenBounds();
  if (bounds) sendEvent('model_bounds', bounds);
}

function nearestHumanoidBone(point) {
  if (!vrm || !vrm.humanoid || !vrm.humanoid.humanBones) return '';
  let bestName = '';
  let bestDistance = Infinity;
  vrm.scene.updateMatrixWorld(true);
  for (const [name, entry] of Object.entries(vrm.humanoid.humanBones)) {
    const node = entry && entry.node;
    if (!node || typeof node.getWorldPosition !== 'function') continue;
    node.getWorldPosition(boneScratch);
    const distance = boneScratch.distanceToSquared(point);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestName = String(name);
    }
  }
  return bestName;
}

function nearestHumanoidBoneScreen(x, y) {
  if (!vrm || !vrm.humanoid || !vrm.humanoid.humanBones) {
    return { name: '', distance: Infinity };
  }
  vrm.scene.updateMatrixWorld(true);
  camera.updateMatrixWorld(true);
  const width = Math.max(1, window.innerWidth);
  const height = Math.max(1, window.innerHeight);
  const point = new THREE.Vector3();
  let bestName = '';
  let bestDistance = Infinity;
  for (const [name, entry] of Object.entries(vrm.humanoid.humanBones)) {
    const node = entry && entry.node;
    if (!node || typeof node.getWorldPosition !== 'function') continue;
    node.getWorldPosition(point);
    point.project(camera);
    const px = (point.x * 0.5 + 0.5) * width;
    const py = (-point.y * 0.5 + 0.5) * height;
    const distance = Math.hypot(px - x, py - y);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestName = String(name);
    }
  }
  return { name: bestName, distance: bestDistance };
}

function cheapRaycastAt(screenX, screenY) {
  const perfStart = perfEnabled ? performance.now() : 0;
  if (perfEnabled) perfWindow.raycastCalls += 1;
  const x = Number(screenX);
  const y = Number(screenY);
  if (!vrm || !renderer || !Number.isFinite(x) || !Number.isFinite(y)) {
    if (perfEnabled) perfWindow.raycastMs += performance.now() - perfStart;
    return null;
  }
  const bounds = modelScreenBounds();
  const inside = Boolean(
    bounds
    && x >= bounds.x && x <= bounds.x + bounds.width
    && y >= bounds.y && y <= bounds.y + bounds.height
  );
  const nearest = inside
    ? nearestHumanoidBoneScreen(x, y)
    : { name: '', distance: Infinity };
  const threshold = bounds
    ? Math.max(18, Math.min(64, bounds.height * 0.12))
    : 32;
  const bone = nearest.distance <= threshold ? nearest.name : '';
  const data = {
    inside,
    bone,
    zone: ZONE_BONES[bone] || '',
    screen_x: x,
    screen_y: y,
  };
  lastHit = data;
  window.vrmLastHit = data;
  sendEvent('hit', data);
  if (perfEnabled) perfWindow.raycastMs += performance.now() - perfStart;
  return data;
}

function requestRaycast(screenX, screenY, precise = false) {
  if (loadingModel) return;
  if (performance.now() - lastViewChangeAt < 200) return;
  if (probeTimer) clearTimeout(probeTimer);
  pendingProbe = { x: Number(screenX), y: Number(screenY), precise };
  probeTimer = window.setTimeout(() => {
    probeTimer = 0;
    const probe = pendingProbe;
    pendingProbe = null;
    if (!probe) return;
    if (probe.precise) raycastAt(probe.x, probe.y);
    else cheapRaycastAt(probe.x, probe.y);
  }, PROBE_DEBOUNCE_MS);
}

function raycastAt(screenX, screenY) {
  const perfStart = perfEnabled ? performance.now() : 0;
  if (perfEnabled) perfWindow.raycastCalls += 1;
  const x = Number(screenX);
  const y = Number(screenY);
  if (!vrm || !renderer || !Number.isFinite(x) || !Number.isFinite(y)) {
    if (perfEnabled) perfWindow.raycastMs += performance.now() - perfStart;
    return null;
  }
  const width = Math.max(1, window.innerWidth);
  const height = Math.max(1, window.innerHeight);
  rayNdc.set((x / width) * 2.0 - 1.0, -((y / height) * 2.0 - 1.0));
  camera.updateMatrixWorld(true);
  vrm.scene.updateMatrixWorld(true);
  raycaster.setFromCamera(rayNdc, camera);
  const hits = raycaster.intersectObject(vrm.scene, true);

  let data;
  if (!hits.length) {
    data = {
      inside: false,
      bone: '',
      zone: '',
      screen_x: x,
      screen_y: y,
    };
  } else {
    const hit = hits[0];
    const bone = nearestHumanoidBone(hit.point);
    data = {
      inside: true,
      bone,
      zone: ZONE_BONES[bone] || '',
      position: [hit.point.x, hit.point.y, hit.point.z],
      distance: hit.distance,
      screen_x: x,
      screen_y: y,
    };
  }
  lastHit = data;
  window.vrmLastHit = data;
  sendEvent('hit', data);
  if (perfEnabled) perfWindow.raycastMs += performance.now() - perfStart;
  return data;
}

function armPoseSnapshot() {
  const names = ['leftUpperArm', 'leftHand', 'rightUpperArm', 'rightHand'];
  const out = {};
  if (!vrm || !vrm.humanoid) return out;
  vrm.scene.updateMatrixWorld(true);
  for (const name of names) {
    const node = vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) continue;
    const point = node.getWorldPosition(new THREE.Vector3());
    out[name] = { x: point.x, y: point.y, z: point.z };
  }
  return out;
}

function boneScreenPoint(name) {
  if (!vrm) return null;
  const world = boneWorldPosition(vrm, String(name));
  if (!world) return null;
  camera.updateMatrixWorld(true);
  world.project(camera);
  const width = Math.max(1, window.innerWidth);
  const height = Math.max(1, window.innerHeight);
  return {
    x: (world.x * 0.5 + 0.5) * width,
    y: (-world.y * 0.5 + 0.5) * height,
  };
}

function raycastZoneAtBone(name) {
  const point = boneScreenPoint(name);
  if (!point) return null;
  return raycastAt(point.x, point.y);
}

function applyAutoBlink(enabled) {
  autoBlinkEnabled = Boolean(enabled);
  window.vrmAutoBlinkEnabled = autoBlinkEnabled;
  if (!vrm) return;
  const manager = vrm.expressionManager;
  if (manager && typeof manager.autoBlink === 'boolean') {
    manager.autoBlink = autoBlinkEnabled;
  }
  if (vrm.autoBlink && typeof vrm.autoBlink === 'object'
      && typeof vrm.autoBlink.enabled === 'boolean') {
    vrm.autoBlink.enabled = autoBlinkEnabled;
  }
}

function setIntentPose(pose) {
  const next = emptyIntentPose();
  if (pose && typeof pose === 'object') {
    if (pose.bones && typeof pose.bones === 'object') {
      for (const [bone, axes] of Object.entries(pose.bones)) {
        if (!axes || typeof axes !== 'object') continue;
        const copy = {};
        for (const axis of ['x', 'y', 'z']) {
          const value = Number(axes[axis]);
          if (Number.isFinite(value)) copy[axis] = value;
        }
        next.bones[bone] = copy;
      }
    }
    if (pose.look_at && typeof pose.look_at === 'object') {
      const yaw = Number(pose.look_at.yaw);
      const pitch = Number(pose.look_at.pitch);
      next.look_at.yaw = Number.isFinite(yaw) ? yaw : 0;
      next.look_at.pitch = Number.isFinite(pitch) ? pitch : 0;
    }
    if (pose.expressions && typeof pose.expressions === 'object') {
      for (const [name, rawWeight] of Object.entries(pose.expressions)) {
        const weight = Number(rawWeight);
        if (Number.isFinite(weight)) {
          next.expressions[name] = Math.max(0, Math.min(1, weight));
        }
      }
    }
    if (typeof pose.auto_blink === 'boolean') {
      next.auto_blink = pose.auto_blink;
    }
  }

  const manager = vrm && vrm.expressionManager;
  const nextNames = new Set(Object.keys(next.expressions));
  if (manager) {
    for (const name of activeIntentExpressions) {
      if (!nextNames.has(name)) manager.setValue(name, 0);
    }
  }
  activeIntentExpressions = nextNames;
  intentPose = next;
  applyAutoBlink(next.auto_blink);
}

function disposeModel() {
  if (!vrm) return;
  pendingProbe = null;
  if (probeTimer) clearTimeout(probeTimer);
  probeTimer = 0;
  intentPose = emptyIntentPose();
  activeIntentExpressions = new Set();
  if (clipFadeTimer) {
    clearTimeout(clipFadeTimer);
    clipFadeTimer = 0;
  }
  if (animationMixer) {
    animationMixer.removeEventListener('finished', onClipFinished);
    animationMixer.stopAllAction();
    animationMixer.uncacheRoot(vrm.scene);
    animationMixer = null;
  }
  activeClipAction = null;
  activeClipName = '';
  calibrationState = null;
  lastHit = null;
  modelBoundsCache = new THREE.Box3();
  window.vrmLastHit = null;
  applyAutoBlink(true);
  scene.remove(vrm.scene);
  try {
    VRMUtils.deepDispose(vrm.scene);
  } catch (err) {
    console.warn('[vrm] deepDispose failed', err);
  }
  vrm = null;
  modelUrl = null;
}

function resolveModelUrl(path) {
  if (!path) return '';
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(path)) return path;
  return new URL(String(path).replace(/\\/g, '/'), window.location.href).href;
}

function loadModel(command) {
  if (!renderer) {
    reportError('Cannot load a model because WebGL is unavailable.');
    return;
  }
  const loadStarted = performance.now();
  const generation = ++loadGeneration;
  loadingModel = true;
  const expectedBytes = Number(command.total_bytes) || 0;
  const rawPath = command.url || command.path || '';
  const nextUrl = resolveModelUrl(rawPath);
  if (!nextUrl) {
    loadingModel = false;
    reportError('load_model was called without a path.');
    return;
  }

  sendEvent('frame_info', { fps: 0, width: window.innerWidth, height: window.innerHeight });
  loader.load(
    nextUrl,
    async (gltf) => {
      if (generation !== loadGeneration) return;
      const parsedAt = performance.now();
      const loaded = gltf.userData.vrm;
      if (!loaded) {
        loadingModel = false;
        reportError('The file loaded but contains no VRM data.', nextUrl);
        return;
      }

      if (loaded.lookAt) {
        // Intent lookAt owns the yaw/pitch; do not let a cursor target fight it.
        loaded.lookAt.autoUpdate = false;
      }
      if (loaded.meta && String(loaded.meta.metaVersion) === '0') {
        VRMUtils.rotateVRM0(loaded);
      }
      loaded.scene.traverse((object) => {
        object.frustumCulled = false;
      });

      // Apply the configured rest pose BEFORE the model ever enters the scene,
      // so the first rendered frame can never be a T-pose.
      if (command.rest_pose && typeof command.rest_pose === 'object') {
        restPose = normalizeRestPose(command.rest_pose);
      }
      applyRestPoseToModel(loaded, restPose);
      if (loaded.humanoid && typeof loaded.humanoid.update === 'function') {
        loaded.humanoid.update();
      }

      const preciseBox = computePreciseModelBounds(loaded);
      const saved = command.profile && command.profile.calibration
        ? command.profile.calibration
        : null;
      const framing = computeFraming(loaded, saved, preciseBox);
      if (!framing) {
        loadingModel = false;
        return;
      }
      const preparedAt = performance.now();

      // Compile shaders while the OLD model is still on screen.  The swap is
      // then a single synchronous remove/add/render, with no blank or T-pose
      // frame in between.
      try {
        if (typeof renderer.compileAsync === 'function') {
          await renderer.compileAsync(loaded.scene, camera);
        } else {
          renderer.compile(loaded.scene, camera);
        }
      } catch (err) {
        console.warn('[vrm] shader pre-compile failed', err);
      }
      if (generation !== loadGeneration) return;

      disposeModel();
      vrm = loaded;
      modelUrl = nextUrl;
      window.vrm = vrm;  // Expose for Playwright tests
      calibrationState = framing.calibration;
      baseDistance = framing.distance;
      modelCenter.copy(framing.center);
      modelBoundsCache = preciseBox;
      scene.add(vrm.scene);
      applyAutoBlink(intentPose.auto_blink);
      applyView();
      renderer.render(scene, camera);
      const renderedAt = performance.now();
      loadingModel = false;
      window.vrmLoadedGeneration = generation;
      // Captured synchronously on the very first frame the swapped model is
      // visible; the numeric swap test asserts this is already the rest pose.
      window.vrmSwapSnapshot = {
        generation,
        first_frame: armPoseSnapshot(),
      };
      if (perfEnabled) {
        perfInitGl();
        perfLog('load', {
          fetch_parse_ms: +(parsedAt - loadStarted).toFixed(2),
          prepare_rest_framing_ms: +(preparedAt - parsedAt).toFixed(2),
          compile_ms: +(renderedAt - preparedAt).toFixed(2),
          time_to_visible_ms: +(renderedAt - loadStarted).toFixed(2),
          shader_programs: renderer.info.programs
            ? renderer.info.programs.length
            : 0,
          url: modelUrl,
        });
      }
      const capabilities = modelCapabilities(vrm);
      capabilities.calibration = calibrationState;
      sendEvent('loaded', { capabilities });
      requestAnimationFrame(reportModelBounds);
    },
    (event) => {
      if (generation !== loadGeneration || !event) return;
      const total = Number(event.total) || expectedBytes;
      const loaded = Number(event.loaded) || 0;
      const percent = total > 0 ? Math.max(0, Math.min(1, loaded / total)) : null;
      sendEvent('load_progress', {
        loaded,
        ...(total > 0 ? { total, percent } : {}),
      });
      if (total > 0) {
        console.debug('[vrm] loading', Math.round(percent * 100), '%');
      }
    },
    (error) => {
      if (generation !== loadGeneration) return;
      loadingModel = false;
      reportError(
        'Could not load the VRM file.',
        error && error.message ? error.message : String(error),
      );
    },
  );
}

// Apply rest pose + intent offsets as BASE before vrm.update() each frame.
// Uses normalized bones (not raw) so humanoid.update() doesn't overwrite.
function normalizeRestPose(bones) {
  const out = {};
  for (const [boneName, axes] of Object.entries(bones || {})) {
    if (!axes || typeof axes !== 'object') continue;
    const stored = { x: 0, y: 0, z: 0 };
    if (typeof axes.x === 'number') stored.x = axes.x;
    if (typeof axes.y === 'number') stored.y = axes.y;
    if (typeof axes.z === 'number') stored.z = axes.z;
    out[boneName] = stored;
  }
  return out;
}

function applyRestPoseToModel(model, pose) {
  if (!model || !model.humanoid) return 0;
  let applied = 0;
  for (const [boneName, stored] of Object.entries(pose || {})) {
    try {
      const node = model.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        console.debug('[vrm] rest_pose: normalized bone not found:', boneName);
        continue;
      }
      node.rotation.x = stored.x;
      node.rotation.y = stored.y;
      node.rotation.z = stored.z;
      node.rotation.order = 'XYZ';
      applied += 1;
    } catch (err) {
      console.warn('[vrm] rest_pose bone error:', boneName, err);
    }
  }
  return applied;
}

function applyRestPose(bones) {
  if (!vrm || !vrm.humanoid) return;
  // The configured rest pose survives model swaps: it is a property of the
  // character rig, not of the file currently loaded.
  restPose = normalizeRestPose(bones);
  const applied = applyRestPoseToModel(vrm, restPose);
  console.log('[vrm] rest pose stored:', applied, 'bones');
}

function applyLookAtAndExpressions(clearMissing = true) {
  if (vrm.lookAt) {
    vrm.lookAt.yaw = intentPose.look_at.yaw || 0;
    vrm.lookAt.pitch = intentPose.look_at.pitch || 0;
  }

  const manager = vrm.expressionManager;
  if (!manager) return;
  if (clearMissing) {
    for (const name of activeIntentExpressions) {
      manager.setValue(name, 0);
    }
  }
  for (const [name, weight] of Object.entries(intentPose.expressions)) {
    manager.setValue(name, weight);
  }
}

function applyRestPoseBase() {
  for (const [boneName, rest] of Object.entries(restPose)) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      node.rotation.x = rest.x || 0;
      node.rotation.y = rest.y || 0;
      node.rotation.z = rest.z || 0;
      node.rotation.order = 'XYZ';
    } catch (err) {
      // silent; already warned on first apply
    }
  }
}

const intentEuler = new THREE.Euler(0, 0, 0, 'XYZ');
const intentQuat = new THREE.Quaternion();

function applyIntentAdditive() {
  for (const [boneName, offset] of Object.entries(intentPose.bones)) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      intentEuler.set(offset.x || 0, offset.y || 0, offset.z || 0, 'XYZ');
      intentQuat.setFromEuler(intentEuler);
      node.quaternion.multiply(intentQuat);
    } catch (err) {
      // silent; already warned on first apply
    }
  }
  applyLookAtAndExpressions(false);
}

function applyPoseFrame() {
  if (!vrm || !vrm.humanoid) return;

  const names = new Set([
    ...Object.keys(restPose),
    ...Object.keys(intentPose.bones),
  ]);
  for (const boneName of names) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      const rest = restPose[boneName] || { x: 0, y: 0, z: 0 };
      const offset = intentPose.bones[boneName] || { x: 0, y: 0, z: 0 };
      node.rotation.x = (rest.x || 0) + (offset.x || 0);
      node.rotation.y = (rest.y || 0) + (offset.y || 0);
      node.rotation.z = (rest.z || 0) + (offset.z || 0);
      node.rotation.order = 'XYZ';
    } catch (err) {
      // silent; already warned on first apply
    }
  }
  applyLookAtAndExpressions(true);
}

function applyAnimatedFrame(dt) {
  if (!vrm || !vrm.humanoid) return;
  // Order is deliberate: rest pose is the floor, the VRMA clip plays over it,
  // and the director's procedural intents are added on top of the clip.
  applyRestPoseBase();
  if (animationMixer) animationMixer.update(dt);
  applyIntentAdditive();
}

function loadClipAnimation(name, url) {
  return new Promise((resolve, reject) => {
    loader.load(
      url,
      (gltf) => {
        const animations = gltf.userData.vrmAnimations;
        if (!animations || !animations.length) {
          reject(new Error(`No VRMA animation found in ${url}`));
          return;
        }
        clipAnimations.set(name, animations[0]);
        resolve(animations[0]);
      },
      undefined,
      (error) => reject(error || new Error(`Could not load ${url}`)),
    );
  });
}

function onClipFinished(event) {
  if (!activeClipAction || event.action !== activeClipAction) return;
  const name = activeClipName;
  activeClipAction.fadeOut(0.25);
  const finished = activeClipAction;
  if (clipFadeTimer) clearTimeout(clipFadeTimer);
  clipFadeTimer = window.setTimeout(() => {
    clipFadeTimer = 0;
    if (activeClipAction === finished) {
      finished.stop();
      activeClipAction = null;
      activeClipName = '';
    }
  }, 300);
  sendEvent('clip_finished', { name });
}

async function playClip(command) {
  const name = String(command.name || '');
  const loops = Math.max(0, Math.floor(Number(command.loops ?? 1)));
  const url = resolveModelUrl(command.url || '');
  if (!name || !url || !vrm) {
    console.debug('[vrm] clip not started (missing name/url/model)', name);
    return;
  }
  let animation = clipAnimations.get(name);
  if (!animation) {
    let pending = clipLoads.get(name);
    if (!pending) {
      pending = loadClipAnimation(name, url);
      clipLoads.set(name, pending);
    }
    try {
      animation = await pending;
    } catch (err) {
      clipLoads.delete(name);
      reportError(`Could not load animation ${name}.`, String(err && err.message ? err.message : err));
      return;
    }
  }
  if (!vrm) return;

  const missing = [];
  for (const bone of animation.humanoidTracks.rotation.keys()) {
    if (!vrm.humanoid.getNormalizedBoneNode(bone)) missing.push(bone);
  }
  for (const bone of animation.humanoidTracks.translation.keys()) {
    if (!vrm.humanoid.getNormalizedBoneNode(bone)) missing.push(bone);
  }
  if (missing.length) {
    console.debug(
      '[vrm] clip', name, 'skips missing humanoid bones:', missing.join(', ')
    );
  }

  const clip = createVRMAnimationClip(animation, vrm);
  if (!clip || !clip.tracks.length) {
    console.debug('[vrm] clip has no tracks usable by this model:', name);
    return;
  }
  if (!animationMixer) {
    animationMixer = new THREE.AnimationMixer(vrm.scene);
    animationMixer.addEventListener('finished', onClipFinished);
  }
  const action = animationMixer.clipAction(clip);
  action.reset();
  action.setEffectiveTimeScale(1);
  action.setEffectiveWeight(1);
  action.clampWhenFinished = true;
  if (loops <= 1) action.setLoop(THREE.LoopOnce, 1);
  else action.setLoop(THREE.LoopRepeat, loops);

  if (activeClipAction && activeClipAction !== action) {
    const previous = activeClipAction;
    previous.fadeOut(0.25);
    window.setTimeout(() => {
      if (activeClipAction !== previous) previous.stop();
    }, 300);
  }
  if (clipFadeTimer) {
    clearTimeout(clipFadeTimer);
    clipFadeTimer = 0;
  }
  activeClipAction = action;
  activeClipName = name;
  action.fadeIn(0.25).play();
}

function stopClip() {
  const action = activeClipAction;
  if (!action) return;
  action.fadeOut(0.25);
  if (clipFadeTimer) clearTimeout(clipFadeTimer);
  clipFadeTimer = window.setTimeout(() => {
    clipFadeTimer = 0;
    if (activeClipAction === action) {
      action.stop();
      activeClipAction = null;
      activeClipName = '';
    }
  }, 300);
}

function handleGesture(name, args) {
  switch (name) {
    case 'rest_pose':
      applyRestPose(args.bones || {});
      // The loaded event and first framing run on the T-pose box.  Re-frame
      // from the fresh rest-pose bounds, keeping the calibrated head/hips
      // framing, then report the new hit-test box.
      if (vrm) {
        refreshModelBounds(vrm, true);
        frameModel(vrm, calibrationState);
      }
      requestAnimationFrame(reportModelBounds);
      break;
    case 'camera':
      if (args && Number.isFinite(Number(args.fov))) {
        camera.fov = Math.max(20, Math.min(70, Number(args.fov)));
        camera.updateProjectionMatrix();
        if (vrm) frameModel(vrm, calibrationState);
        requestAnimationFrame(reportModelBounds);
      }
      break;
    case 'set_scale':
      // Step 12 will implement camera-based scale.
      console.debug('[vrm] set_scale', args.scale);
      break;
    case 'set_offset':
      console.debug('[vrm] set_offset', args.x, args.y);
      break;
    case 'set_idle':
      console.debug('[vrm] set_idle', args.enabled);
      break;
    case 'touch':
    case 'look':
      console.debug('[vrm] gesture', name, args);
      break;
    default:
      console.debug('[vrm] gesture', name, args);
  }
}

function handleCommand(raw) {
  let command;
  try {
    command = JSON.parse(raw);
  } catch (err) {
    reportError('Invalid JSON command.', err.message);
    return;
  }
  if (!command || typeof command.type !== 'string') {
    reportError('Command is missing its type.');
    return;
  }
  perfCountCommand(command.type);

  switch (command.type) {
    case 'load_model':
      loadModel(command);
      break;
    case 'hit_test':
      requestRaycast(command.x, command.y, Boolean(command.precise));
      break;
    case 'set_intents':
      if (command.pose) {
        setIntentPose(command.pose);
      } else {
        // Old Python peers only sent semantic intents; the page does not map
        // intent names itself, so there is nothing safe to apply yet.
        console.debug(
          '[vrm] intents without a mapped pose',
          command.additive || {},
          command.override || {},
        );
      }
      break;
    case 'set_mood':
      console.debug('[vrm] mood', command.mood);
      break;
    case 'set_expression':
      if (vrm && vrm.expressionManager) {
        vrm.expressionManager.setValue(command.name, command.weight ?? 1.0);
      }
      break;
    case 'play_gesture':
      handleGesture(command.name, command.args || {});
      break;
    case 'set_frame':
      sizeRenderer(command.width, command.height);
      requestAnimationFrame(reportModelBounds);
      break;
    case 'set_fps':
      targetFps = Math.max(1, Math.min(240, command.fps));
      break;
    case 'set_view':
      setView(command.yaw, command.pitch, command.zoom);
      requestAnimationFrame(reportModelBounds);
      break;
    case 'play_clip':
      playClip(command);
      break;
    case 'stop_clip':
      stopClip();
      break;
    case 'set_perf':
      perfEnabled = Boolean(command.enabled);
      perfWindow = emptyPerfWindow();
      if (perfEnabled) {
        perfInitGl();
        perfLog('enabled', {
          dpr: window.devicePixelRatio,
          canvas_css: [canvas.clientWidth, canvas.clientHeight],
          canvas_px: [canvas.width, canvas.height],
          gl_renderer: perfGlInfo ? perfGlInfo.renderer : '',
          gl_vendor: perfGlInfo ? perfGlInfo.vendor : '',
        });
      }
      break;
    case 'dispose':
      loadGeneration += 1;
      loadingModel = false;
      disposeModel();
      break;
    default:
      reportError(`Unknown command type: ${command.type}`);
      break;
  }
}

function animate(now) {
  requestAnimationFrame(animate);
  if (!renderer) return;
  if (now - lastRenderAt < (1000.0 / targetFps) - 0.5) return;
  lastRenderAt = now;

  const dt = Math.min((now - lastFrameAt) / 1000.0, 0.1);
  lastFrameAt = now;
  const poseStart = perfEnabled ? performance.now() : 0;
  if (activeClipAction) applyAnimatedFrame(dt);
  else applyPoseFrame();
  const poseEnd = perfEnabled ? performance.now() : 0;
  if (vrm) vrm.update(dt);
  const updateEnd = perfEnabled ? performance.now() : 0;
  renderer.render(scene, camera);
  const renderEnd = perfEnabled ? performance.now() : 0;
  if (perfEnabled) {
    perfWindow.frames += 1;
    perfWindow.applyMs += poseEnd - poseStart;
    perfWindow.updateMs += updateEnd - poseEnd;
    perfWindow.renderMs += renderEnd - updateEnd;
  }

  frames += 1;
  if (now - lastInfoAt >= 1000) {
    const elapsed = Math.max(now - lastInfoAt, 1);
    sendEvent('frame_info', {
      fps: (frames * 1000.0) / elapsed,
      draw_calls: renderer.info.render.calls,
      triangles: renderer.info.render.triangles,
      width: window.innerWidth,
      height: window.innerHeight,
    });
    perfFlush(now);
    frames = 0;
    lastInfoAt = now;
  }
}

window.addEventListener('resize', () => {
  sizeRenderer(window.innerWidth, window.innerHeight);
  requestAnimationFrame(reportModelBounds);
});

// Expose for Playwright tests
window.vrm = null;
window.vrmAutoBlinkEnabled = true;
window.handleCommand = handleCommand;
// Debug helpers for the Playwright bounds check.
window.vrmModelWorldBounds = modelWorldBounds;
window.vrmModelScreenBounds = modelScreenBounds;
window.vrmRefreshModelBounds = refreshModelBounds;
window.vrmModelBoundsCached = () => modelBoundsCache.clone();
window.vrmBindPoseWorldBounds = () => new THREE.Box3().setFromObject(vrm.scene);
window.vrmSetView = setView;
window.vrmViewState = viewState;
window.vrmCapabilities = () => {
  if (!vrm) return null;
  const capabilities = modelCapabilities(vrm);
  capabilities.calibration = calibrationState;
  return capabilities;
};
window.vrmCalibration = () => calibrationState;
window.vrmBoneScreenPoint = boneScreenPoint;
window.vrmArmPoseSnapshot = armPoseSnapshot;
window.vrmRaycast = raycastAt;
window.vrmRaycastZoneAtBone = raycastZoneAtBone;
window.vrmPlayClip = playClip;
window.vrmStopClip = stopClip;
window.vrmClipState = () => ({
  name: activeClipName,
  active: Boolean(activeClipAction),
  weight: activeClipAction ? activeClipAction.getEffectiveWeight() : 0,
  loaded: [...clipAnimations.keys()],
});
window.vrmClipTrackNames = (name) => {
  const animation = clipAnimations.get(name);
  if (!animation || !vrm) return [];
  return createVRMAnimationClip(animation, vrm).tracks.map((track) => track.name);
};
window.vrmPauseClip = (paused) => {
  if (activeClipAction) activeClipAction.paused = Boolean(paused);
};
window.vrmBoneQuaternion = (name) => {
  const node = vrm && vrm.humanoid
    ? vrm.humanoid.getNormalizedBoneNode(name)
    : null;
  return node
    ? [node.quaternion.x, node.quaternion.y, node.quaternion.z, node.quaternion.w]
    : null;
};
window.vrmLastHit = null;

sizeRenderer(window.innerWidth, window.innerHeight, true);
if (renderer) requestAnimationFrame(animate);

if (typeof QWebChannel === 'undefined' || !window.qt || !qt.webChannelTransport) {
  reportError('QWebChannel is unavailable; this page must run inside the VRM widget.');
} else {
  new QWebChannel(qt.webChannelTransport, (channel) => {
    bridge = channel.objects.bridge;
    if (!bridge) {
      reportError('QWebChannel bridge object is missing.');
      return;
    }
    bridge.command.connect(handleCommand);
    flushPendingEvents();
    if (rendererError) return;
    sendEvent('ready', { protocol: 1, renderer: 'vrm' });
  });
}
