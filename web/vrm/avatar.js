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
import {
  VIEW_ZOOM_MIN,
  VIEW_ZOOM_MAX,
  VIEW_TWEEN_MS,
  clampNumber,
  wrapDegrees,
  clampViewObject,
  lerpAngle,
  presetViewTarget,
  updateViewBasis as syncViewBasis,
  computeViewTarget,
  placeCameraForView,
} from './view_engine.js';
import {
  applyEffectiveFaceCaps,
  DEFAULT_FACE_CAPS,
  measureExpressionConflicts,
  normalizeExpressionOverrides,
} from './expression_conflicts.js';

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
// Step 19: the configured rest_pose is an additive offset on top of the
// baseline captured from each loaded model's normalized humanoid bones.
// modelRestPose is that per-model baseline, effectiveRestPose is their sum,
// and every pose/gesture/hand layer is applied relative to it.
let restPose = {};
let modelRestPose = {};
let effectiveRestPose = {};
let modelRestInfo = { bones: 0, url: '' };
let intentPose = emptyIntentPose();
let preparingModel = false;
let poseNotices = [];
let lastHandMissingKey = '';
let lastIntentMissingKey = '';
// Explicit expression layer ownership (recomputed fresh each frame; never
// accumulated from manager.getValue()).
let activeIntentExpressions = new Set();
const poseManagedExpressions = new Set();
const writtenExpressions = new Set();
const directExpressions = new Map();
let faceCaps = { ...DEFAULT_FACE_CAPS };
let autoBlinkEnabled = true;
let calibrationState = null;
let lastHit = null;
let loadingModel = false;
let loadGeneration = 0;
let lastViewChangeAt = 0;
let pendingProbe = null;
let probeTimer = 0;
const PROBE_DEBOUNCE_MS = 120;

// Step 16h: low-resolution silhouette for Windows click-through.  The model is
// rendered into a small offscreen target at most ten times a second, the alpha
// channel is packed into a 1-bit mask, and the host uses it to pass clicks over
// empty space through to the desktop.  This path never reads back the full-size
// framebuffer and never raycasts the skinned meshes.
const SILHOUETTE_MAX_SIDE = 192;
const SILHOUETTE_MIN_INTERVAL_MS = 100;
const SILHOUETTE_ALPHA_THRESHOLD = 8;
let silhouetteTarget = null;
let silhouettePixels = null;
let silhouetteWidth = 0;
let silhouetteHeight = 0;
let silhouetteLastAt = 0;
let silhouetteLastKey = '';
let silhouetteLast = null;
let silhouetteEnabled = true;
let silhouetteReadPending = null;
let silhouetteGeneration = 0;
let silhouetteStats = {
  captures: 0,
  sent: 0,
  lastMs: 0,
  totalMs: 0,
  lastReadbackMs: 0,
  totalReadbackMs: 0,
};
const silhouetteClearColor = new THREE.Color();
const silhouetteScratchColor = new THREE.Color();

// Step 16: VRMA clips.  Clip data is model-independent and cached by name;
// AnimationActions/Mixers are rebuilt for each loaded model.
let animationMixer = null;
let activeClipAction = null;
let activeClipTrackNodes = null;
let handPoseTarget = {};
// Bones the hand-pose layer has ever driven: they must be reset to rest each
// frame even after the target drops them (otherwise a cleared pose sticks).
const handPoseManaged = new Set();

// Step 17: pose timeline layer.  Keys arrive already expanded by Python's
// body-spec engine into relative bone degrees plus expressions/gaze.  The
// browser only interpolates, rate-limits and fades, so the Studio and the pet
// share the same numeric pose definition.
let poseLayer = null;
let poseManaged = new Set();
let poseRuntimeMissing = new Set();
let poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
let poseWeight = 0;
let poseLastDegrees = null;
const POSE_GAZE_SCALE_RAD = THREE.MathUtils.degToRad(30);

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

// Step 19: skipping a bone absent from the loaded humanoid is expected for
// sparse rigs, but never silent.  Each skip is visible in the console, in a
// protocol pose_notice event and in window.vrmPoseNotices().  The caller
// deduplicates across keys/frames; one notice may list several bones.
function noteMissingBones(context, bones, options = {}) {
  const unique = [...new Set(
    (Array.isArray(bones) ? bones : [bones]).filter(Boolean).map(String),
  )].sort();
  if (!unique.length) return null;
  const target = options.name ? ` (${options.name})` : '';
  const message = [
    `${context}${target}: skipping humanoid bone(s) not present in this model:`,
    unique.join(', '),
  ].join(' ');
  console.warn('[vrm]', message);
  const notice = {
    context: String(context || 'pose'),
    name: String(options.name || ''),
    missing_bones: unique,
    message,
    at: Date.now(),
  };
  poseNotices.push(notice);
  if (poseNotices.length > 100) poseNotices.shift();
  sendEvent('pose_notice', {
    message,
    name: notice.name || notice.context,
    missing_bones: unique,
  });
  return notice;
}

function clearPoseNotices() {
  poseNotices = [];
  lastHandMissingKey = '';
  lastIntentMissingKey = '';
}

function noteRuntimeMissingOnce(context, boneName, name = '') {
  const key = `${context}:${name}:${boneName}`;
  if (poseRuntimeMissing.has(key)) return;
  poseRuntimeMissing.add(key);
  noteMissingBones(context, [boneName], { name });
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
// ``panX/panY/panZ`` are a world-space offset from the framing centre in units
// of ``baseDistance`` (the calibrated full-body distance), applied along the
// camera's screen-right, screen-up and view direction.  Keeping the offset in
// framing units makes it resolution independent and lets zoom-to-cursor keep
// the point under the mouse fixed in 3D (the depth term is ``panZ``).
const viewState = {
  yaw: 11, pitch: 3, zoom: 1, panX: 0, panY: 0, panZ: 0,
};
// Step 16c: the final look-at clamp.  The neck+head chain is allowed to turn
// this far relative to the chest; anything beyond is clamped after clips and
// intents are composed (a clip can add head motion the Python intent map
// cannot see).
const HEAD_YAW_LIMIT_DEG = 50.0;
const HEAD_PITCH_LIMIT_DEG = 35.0;
// Step 16e: per-arm-joint safety table (degrees, absolute Euler component).
// Generous enough for every authored gesture, tight enough to stop a flipped
// elbow or a shoulder driven past anatomical range.
const ARM_JOINT_LIMITS = {
  UpperArm: { x: 170.0, y: 170.0, z: 170.0 },
  LowerArm: { x: 160.0, y: 160.0, z: 160.0 },
  Hand: { x: 85.0, y: 85.0, z: 85.0 },
};
const armClampEuler = new THREE.Euler(0, 0, 0, 'XYZ');

const modelCenter = new THREE.Vector3(0, 1.0, 0);
let baseDistance = 2.6;
let viewTween = null;

const viewDirection = new THREE.Vector3(0, 0, 1);
const viewRight = new THREE.Vector3(1, 0, 0);
const viewUp = new THREE.Vector3(0, 1, 0);
const viewTarget = new THREE.Vector3(0, 1.0, 0);
const focusScratch = new THREE.Vector3();
const focusProjected = new THREE.Vector3();

const headWorldQuat = new THREE.Quaternion();
const chestWorldQuat = new THREE.Quaternion();
const relativeQuat = new THREE.Quaternion();
const desiredWorldQuat = new THREE.Quaternion();
const parentWorldQuat = new THREE.Quaternion();
const relativeEuler = new THREE.Euler(0, 0, 0, 'YXZ');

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

// VRoid Photo Booth-style directional key light plus controlled support
// lights.  The defaults are deliberately restrained: the old static rig
// summed far above 1 and clipped pale MToon materials to flat white.
const LIGHTING_DEFAULTS = Object.freeze({
  horizontal_angle: -32.0,
  vertical_angle: 32.0,
  intensity: 1.15,
  color: '#ffffff',
  ambient_intensity: 0.40,
  fill_intensity: 0.12,
  rim_intensity: 0.35,
});
const ambientLight = new THREE.HemisphereLight(
  0xffffff, 0x3b3f4d, LIGHTING_DEFAULTS.ambient_intensity,
);
scene.add(ambientLight);
const keyLight = new THREE.DirectionalLight(0xffffff, LIGHTING_DEFAULTS.intensity);
scene.add(keyLight);
const fillLight = new THREE.DirectionalLight(0xffffff, LIGHTING_DEFAULTS.fill_intensity);
fillLight.position.set(2.0, 1.2, 1.0);
scene.add(fillLight);
const rimLight = new THREE.DirectionalLight(0xffffff, LIGHTING_DEFAULTS.rim_intensity);
rimLight.position.set(1.5, 2.2, -3.0);
scene.add(rimLight);

let lightingState = { ...LIGHTING_DEFAULTS };

function lightingNumber(value, fallback, low, high) {
  const number = Number(value);
  return Number.isFinite(number) ? clampNumber(number, low, high) : fallback;
}

function lightingColor(value, fallback) {
  return typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
}

function applyLighting(settings = {}) {
  const raw = settings && typeof settings === 'object' ? settings : {};
  const horizontal = lightingNumber(
    raw.horizontal_angle, LIGHTING_DEFAULTS.horizontal_angle, -180, 180,
  );
  const vertical = lightingNumber(
    raw.vertical_angle, LIGHTING_DEFAULTS.vertical_angle, -90, 90,
  );
  const intensity = lightingNumber(
    raw.intensity, LIGHTING_DEFAULTS.intensity, 0, 2,
  );
  const color = lightingColor(raw.color, LIGHTING_DEFAULTS.color).toLowerCase();
  const ambient = lightingNumber(
    raw.ambient_intensity, LIGHTING_DEFAULTS.ambient_intensity, 0, 2,
  );
  const fill = lightingNumber(
    raw.fill_intensity, LIGHTING_DEFAULTS.fill_intensity, 0, 2,
  );
  const rim = lightingNumber(
    raw.rim_intensity, LIGHTING_DEFAULTS.rim_intensity, 0, 2,
  );

  const h = THREE.MathUtils.degToRad(horizontal);
  const v = THREE.MathUtils.degToRad(vertical);
  const cosV = Math.cos(v);
  // Horizontal 0 is straight from the camera/front (+Z); negative moves the
  // light toward the viewer's left (-X).  Vertical raises it above the floor.
  keyLight.position.set(
    Math.sin(h) * cosV * 5.0,
    Math.sin(v) * 5.0,
    Math.cos(h) * cosV * 5.0,
  );
  keyLight.intensity = intensity;
  keyLight.color.set(color);
  ambientLight.intensity = ambient;
  fillLight.intensity = fill;
  rimLight.intensity = rim;
  lightingState = {
    horizontal_angle: horizontal,
    vertical_angle: vertical,
    intensity,
    color,
    ambient_intensity: ambient,
    fill_intensity: fill,
    rim_intensity: rim,
  };
  return { ...lightingState };
}

applyLighting(LIGHTING_DEFAULTS);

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

function updateViewBasis() {
  syncViewBasis(viewState, viewDirection, viewRight, viewUp);
}

function viewTargetFromState(state = viewState) {
  updateViewBasis();
  return computeViewTarget(
    state,
    modelCenter,
    baseDistance,
    viewDirection,
    viewRight,
    viewUp,
    viewTarget,
  );
}

function applyView() {
  const target = viewTargetFromState();
  placeCameraForView(camera, viewState, target, baseDistance, viewDirection);
}

function setView(yaw, pitch, zoom, panX, panY, panZ, easeMs) {
  const next = clampViewObject({
    yaw: Number.isFinite(Number(yaw)) ? Number(yaw) : viewState.yaw,
    pitch: Number.isFinite(Number(pitch)) ? Number(pitch) : viewState.pitch,
    zoom: Number.isFinite(Number(zoom)) ? Number(zoom) : viewState.zoom,
    panX: Number.isFinite(Number(panX)) ? Number(panX) : viewState.panX,
    panY: Number.isFinite(Number(panY)) ? Number(panY) : viewState.panY,
    panZ: Number.isFinite(Number(panZ)) ? Number(panZ) : viewState.panZ,
  });
  lastViewChangeAt = performance.now();
  const duration = Number(easeMs);
  if (Number.isFinite(duration) && duration > 0) {
    startViewTween(next, duration);
  } else {
    viewTween = null;
    Object.assign(viewState, next);
    if (vrm) applyView();
  }
}

function startViewTween(target, durationMs) {
  viewTween = {
    from: { ...viewState },
    to: clampViewObject(target),
    start: performance.now(),
    duration: Math.max(1, Number(durationMs) || VIEW_TWEEN_MS),
  };
  if (vrm) applyView();
}

function stepViewTween(now) {
  if (!viewTween) return false;
  const elapsed = now - viewTween.start;
  const t = Math.min(1, Math.max(0, elapsed / viewTween.duration));
  // Smoothstep gives a short ease-in/ease-out with no allocations.
  const k = t * t * (3 - 2 * t);
  const from = viewTween.from;
  const to = viewTween.to;
  viewState.yaw = lerpAngle(from.yaw, to.yaw, k);
  viewState.pitch = from.pitch + (to.pitch - from.pitch) * k;
  viewState.zoom = from.zoom + (to.zoom - from.zoom) * k;
  viewState.panX = from.panX + (to.panX - from.panX) * k;
  viewState.panY = from.panY + (to.panY - from.panY) * k;
  viewState.panZ = from.panZ + (to.panZ - from.panZ) * k;
  applyView();
  if (t >= 1) {
    viewTween = null;
    sendViewState(to);
  }
  return true;
}

function sendViewState(state = viewState) {
  sendEvent('view_state', {
    yaw: state.yaw,
    pitch: state.pitch,
    zoom: state.zoom,
    pan_x: state.panX,
    pan_y: state.panY,
    pan_z: state.panZ,
  });
}

// Step 16h: silhouette capture ------------------------------------------------

function resetSilhouette() {
  silhouetteLastKey = '';
  silhouetteLast = null;
  silhouetteLastAt = 0;
  // Keep an in-flight readback promise: its result is discarded by generation,
  // and starting a second read into the same pixel buffer would race it.
  silhouetteGeneration += 1;
}

function silhouetteViewport() {
  const vw = Math.max(
    1, Math.floor(canvas.clientWidth || window.innerWidth || 1),
  );
  const vh = Math.max(
    1, Math.floor(canvas.clientHeight || window.innerHeight || 1),
  );
  const scale = Math.min(1.0, SILHOUETTE_MAX_SIDE / Math.max(vw, vh));
  return {
    vw,
    vh,
    w: Math.max(1, Math.round(vw * scale)),
    h: Math.max(1, Math.round(vh * scale)),
  };
}

function ensureSilhouetteTarget(width, height) {
  if (
    silhouetteTarget
    && silhouetteWidth === width
    && silhouetteHeight === height
  ) {
    return;
  }
  if (silhouetteTarget) silhouetteTarget.dispose();
  silhouetteTarget = new THREE.WebGLRenderTarget(width, height, {
    format: THREE.RGBAFormat,
    type: THREE.UnsignedByteType,
    depthBuffer: true,
    stencilBuffer: false,
  });
  silhouettePixels = new Uint8Array(width * height * 4);
  silhouetteWidth = width;
  silhouetteHeight = height;
  silhouetteLastKey = '';
}

function bytesToBase64(bytes) {
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(
      null, bytes.subarray(i, Math.min(i + chunk, bytes.length)),
    );
  }
  return btoa(binary);
}

function sendSilhouetteEvent(payload) {
  // Do not queue these in pendingEvents before the bridge exists: at 10 Hz a
  // few seconds of loading would otherwise buffer megabytes of bitmaps.  The
  // next capture re-sends the current state anyway.
  if (bridge && typeof bridge.receive === 'function') {
    bridge.receive(JSON.stringify({ type: 'silhouette_mask', ...payload }));
    return true;
  }
  return false;
}

function finishSilhouetteRead(info) {
  const readbackMs = performance.now() - info.started;
  silhouetteStats.lastReadbackMs = readbackMs;
  silhouetteStats.totalReadbackMs += readbackMs;
  silhouetteReadPending = null;
  return processSilhouette(info);
}

function captureSilhouette(now, force = false) {
  if (!renderer || !vrm || !silhouetteEnabled) return null;
  if (silhouetteReadPending) return silhouetteLast;
  if (!force && now - silhouetteLastAt < SILHOUETTE_MIN_INTERVAL_MS) {
    return silhouetteLast;
  }
  silhouetteLastAt = now;
  const { vw, vh, w, h } = silhouetteViewport();
  ensureSilhouetteTarget(w, h);

  const info = { w, h, vw, vh, generation: silhouetteGeneration, started: 0 };
  const previousTarget = renderer.getRenderTarget();
  const previousAlpha = renderer.getClearAlpha();
  renderer.getClearColor(silhouetteClearColor);
  const previousAutoClear = renderer.autoClear;
  const previousScissor = renderer.getScissorTest();
  const started = performance.now();
  info.started = started;
  try {
    renderer.setRenderTarget(silhouetteTarget);
    renderer.setClearColor(silhouetteScratchColor.setRGB(0, 0, 0), 0);
    renderer.autoClear = true;
    renderer.setScissorTest(false);
    renderer.render(scene, camera);
  } catch (err) {
    console.warn('[vrm] silhouette capture failed', err);
    return silhouetteLast;
  } finally {
    renderer.setRenderTarget(previousTarget);
    renderer.setClearColor(silhouetteClearColor, previousAlpha);
    renderer.autoClear = previousAutoClear;
    renderer.setScissorTest(previousScissor);
  }
  silhouetteStats.captures += 1;
  silhouetteStats.lastMs = performance.now() - started;
  silhouetteStats.totalMs += silhouetteStats.lastMs;

  // Prefer the PBO/fence path: a synchronous glReadPixels on the main thread
  // stalls the whole page until the GPU finishes.  Three's async helper falls
  // back internally when the driver lacks the extensions.
  if (typeof renderer.readRenderTargetPixelsAsync === 'function') {
    silhouetteReadPending = renderer.readRenderTargetPixelsAsync(
      silhouetteTarget, 0, 0, w, h, silhouettePixels,
    ).then(
      () => finishSilhouetteRead(info),
      (err) => {
        silhouetteReadPending = null;
        console.warn('[vrm] silhouette async readback failed', err);
        return silhouetteLast;
      },
    );
    return silhouetteLast;
  }

  try {
    renderer.readRenderTargetPixels(
      silhouetteTarget, 0, 0, w, h, silhouettePixels,
    );
  } catch (err) {
    console.warn('[vrm] silhouette readback failed', err);
    return silhouetteLast;
  }
  return finishSilhouetteRead(info);
}

function processSilhouette(info) {
  if (info.generation !== silhouetteGeneration) return silhouetteLast;
  const { w, h, vw, vh } = info;
  // WebGL's readback starts at the bottom-left; pack top-down so row 0 is the
  // top of the window for the Python/Qt point test.
  const total = w * h;
  const bytes = new Uint8Array(Math.ceil(total / 8));
  let count = 0;
  let minX = w;
  let minY = h;
  let maxX = -1;
  let maxY = -1;
  for (let y = 0; y < h; y += 1) {
    const sourceRow = (h - 1 - y) * w * 4;
    for (let x = 0; x < w; x += 1) {
      if (silhouettePixels[sourceRow + x * 4 + 3] < SILHOUETTE_ALPHA_THRESHOLD) {
        continue;
      }
      const index = y * w + x;
      bytes[index >> 3] |= 1 << (7 - (index & 7));
      count += 1;
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
  }

  let hash = 0x811c9dc5;
  for (let i = 0; i < bytes.length; i += 1) {
    hash ^= bytes[i];
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  const hashText = hash.toString(16);
  const key = `${w}x${h}:${vw}x${vh}:${hashText}`;
  if (key !== silhouetteLastKey) {
    const bits = bytesToBase64(bytes);
    silhouetteLast = {
      width: w,
      height: h,
      viewport_width: vw,
      viewport_height: vh,
      coverage: total ? count / total : 0,
      hash: hashText,
      bbox: count ? [minX, minY, maxX, maxY] : null,
      bits,
    };
    const sent = sendSilhouetteEvent({
      width: w,
      height: h,
      bits,
      viewport_width: vw,
      viewport_height: vh,
      coverage: silhouetteLast.coverage,
      hash: hashText,
    });
    if (sent) {
      silhouetteLastKey = key;
      silhouetteStats.sent += 1;
    }
  }
  return silhouetteLast;
}

function setSilhouetteEnabled(enabled) {
  silhouetteEnabled = Boolean(enabled);
  if (!silhouetteEnabled) {
    resetSilhouette();
  }
}

// Step 16c: cheap zoom-to-cursor.  We project a small set of humanoid bones
// (cached world positions, updated once for this wheel event) instead of
// raycasting the skinned meshes, which the 15b performance rule forbids.
const FOCUS_BONES = [
  'head', 'neck', 'chest', 'upperChest', 'spine', 'hips',
  'leftShoulder', 'rightShoulder', 'leftUpperArm', 'rightUpperArm',
  'leftLowerArm', 'rightLowerArm', 'leftHand', 'rightHand',
  'leftUpperLeg', 'rightUpperLeg', 'leftLowerLeg', 'rightLowerLeg',
  'leftFoot', 'rightFoot',
];

function boneWorldPositionByName(name) {
  if (!vrm || !vrm.humanoid) return null;
  const node = vrm.humanoid.getNormalizedBoneNode(name);
  if (!node) return null;
  return node.getWorldPosition(new THREE.Vector3());
}

function focusPointAt(x, y) {
  if (!vrm || !vrm.humanoid) return modelCenter.clone();
  // Bone world matrices are from the last rendered frame; reading them (and
  // their ancestors) is far cheaper than a full scene update or a raycast.
  camera.updateMatrixWorld(true);
  const width = canvas.clientWidth || window.innerWidth || 1;
  const height = canvas.clientHeight || window.innerHeight || 1;
  let best = null;
  let bestDistance = Infinity;
  for (const name of FOCUS_BONES) {
    const node = vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) continue;
    node.getWorldPosition(focusScratch);
    focusProjected.copy(focusScratch).project(camera);
    if (focusProjected.z < -1 || focusProjected.z > 1) continue;
    const sx = (focusProjected.x * 0.5 + 0.5) * width;
    const sy = (-focusProjected.y * 0.5 + 0.5) * height;
    const distance = Math.hypot(sx - x, sy - y);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = (best || new THREE.Vector3()).copy(focusScratch);
    }
  }
  const accept = Math.max(width, height) * 0.45;
  return best && bestDistance <= accept ? best : modelCenter.clone();
}

function setPanFromWorldTarget(worldTarget) {
  updateViewBasis();
  const offset = focusScratch
    .copy(worldTarget)
    .sub(modelCenter)
    .divideScalar(Math.max(baseDistance, 1e-6));
  viewState.panX = offset.dot(viewRight);
  viewState.panY = offset.dot(viewUp);
  viewState.panZ = offset.dot(viewDirection);
}

function zoomAt(x, y, steps) {
  if (!vrm) return;
  applyView();
  const oldZoom = viewState.zoom;
  const targetZoom = clampNumber(
    oldZoom * Math.pow(0.9, Number(steps) || 0), VIEW_ZOOM_MIN, VIEW_ZOOM_MAX,
  );
  const factor = targetZoom / oldZoom;
  if (!Number.isFinite(factor) || Math.abs(factor - 1) < 1e-6) return;
  const focus = focusPointAt(Number(x), Number(y));
  const currentTarget = viewTarget.clone();
  // Exact fixed-point dolly: P + (T - P) * f keeps P on the same view ray.
  const nextTarget = focus
    .clone()
    .multiplyScalar(1 - factor)
    .addScaledVector(currentTarget, factor);
  viewState.zoom = targetZoom;
  setPanFromWorldTarget(nextTarget);
  Object.assign(viewState, clampViewObject(viewState));
  viewTween = null;
  lastViewChangeAt = performance.now();
  applyView();
  requestAnimationFrame(reportModelBounds);
  sendViewState();
}

function applyViewPreset(name) {
  if (!vrm || !vrm.humanoid) return;
  vrm.scene.updateMatrixWorld(true);
  const head = boneWorldPositionByName('head');
  const neck = boneWorldPositionByName('neck');
  const hips = boneWorldPositionByName('hips');
  const leftHand = boneWorldPositionByName('leftHand');
  const rightHand = boneWorldPositionByName('rightHand');

  const next = presetViewTarget(name, {
    state: viewState,
    head,
    neck,
    hips,
    leftHand,
    rightHand,
    center: modelCenter,
    baseDistance,
    cameraAspect: camera.aspect,
    fovDeg: camera.fov,
  });
  lastViewChangeAt = performance.now();
  startViewTween(next, VIEW_TWEEN_MS);
  sendViewState(next);
  requestAnimationFrame(reportModelBounds);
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
  const missing = [];
  if (pose && typeof pose === 'object') {
    if (pose.bones && typeof pose.bones === 'object') {
      for (const [bone, axes] of Object.entries(pose.bones)) {
        if (!axes || typeof axes !== 'object') continue;
        if (vrm && vrm.humanoid
            && !vrm.humanoid.getNormalizedBoneNode(bone)) {
          missing.push(bone);
          continue;
        }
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

  if (missing.length) {
    const key = missing.slice().sort().join(',');
    if (key !== lastIntentMissingKey) {
      noteMissingBones('intent pose', missing, { name: 'intents' });
      lastIntentMissingKey = key;
    }
  } else {
    lastIntentMissingKey = '';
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

// Step 19: every piece of state tied to the loaded rig/pose is cleared here.
// Model swaps call this before capturing the replacement model's normalized
// rest baseline, so no active gesture/hand/clip/expression/rest state from the
// old model can leak into new load or leave the old bones mid-pose.
function clearModelState() {
  resetSilhouette();
  pendingProbe = null;
  if (probeTimer) clearTimeout(probeTimer);
  probeTimer = 0;
  if (clipFadeTimer) {
    clearTimeout(clipFadeTimer);
    clipFadeTimer = 0;
  }
  if (animationMixer) {
    animationMixer.removeEventListener('finished', onClipFinished);
    animationMixer.stopAllAction();
    if (vrm && vrm.scene) animationMixer.uncacheRoot(vrm.scene);
    animationMixer = null;
  }
  activeClipAction = null;
  activeClipName = '';
  activeClipTrackNodes = null;

  if (poseLayer) sendEvent('pose_stopped', {});
  poseLayer = null;
  poseManaged = new Set();
  poseRuntimeMissing = new Set();
  poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
  poseWeight = 0;
  poseLastDegrees = null;

  handPoseTarget = {};
  handPoseManaged.clear();

  if (vrm && vrm.expressionManager) {
    for (const name of new Set([
      ...activeIntentExpressions,
      ...poseManagedExpressions,
      ...writtenExpressions,
      ...directExpressions.keys(),
    ])) {
      vrm.expressionManager.setValue(name, 0);
    }
  }
  intentPose = emptyIntentPose();
  activeIntentExpressions = new Set();
  poseManagedExpressions.clear();
  writtenExpressions.clear();
  directExpressions.clear();
  expressionConflictCache = {};
  expressionOverridePolicy = { normalized: 0, expressions: [] };
  autoBlinkEnabled = true;
  window.vrmAutoBlinkEnabled = autoBlinkEnabled;
  if (vrm) applyAutoBlink(true);

  calibrationState = null;
  lastHit = null;
  window.vrmLastHit = null;
  modelBoundsCache = new THREE.Box3();

  // Rest baselines and configured offsets belong to the replaced model too:
  // the next load captures its own baseline before applying its own config.
  restPose = {};
  modelRestPose = {};
  effectiveRestPose = {};
  modelRestInfo = { bones: 0, url: '' };
  clearPoseNotices();
  window.vrmSwapSnapshot = null;
}

function removeCurrentScene() {
  const old = vrm;
  if (old && old.scene) {
    scene.remove(old.scene);
    try {
      VRMUtils.deepDispose(old.scene);
    } catch (err) {
      console.warn('[vrm] deepDispose failed', err);
    }
  }
  vrm = null;
  modelUrl = null;
  window.vrm = null;
}

function disposeModel() {
  preparingModel = false;
  clearModelState();
  removeCurrentScene();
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

      // Step 19: freeze the old model while the replacement is prepared and
      // clear every model-bound state field before capturing this model's own
      // normalized-bone rest baseline.  Configured rest_pose offsets are then
      // layered as deltas on that baseline before the new model is compiled,
      // so its first rendered frame is already at its own rest pose.
      preparingModel = true;
      clearModelState();
      const capturedRest = captureModelRestPose(loaded);
      modelRestPose = capturedRest;
      restPose = command.rest_pose && typeof command.rest_pose === 'object'
        ? normalizeRestPose(command.rest_pose)
        : {};
      modelRestInfo = {
        bones: Object.keys(capturedRest).length,
        url: nextUrl,
      };
      rebuildEffectiveRestPose(loaded);
      applyEffectiveRestPoseToModel(loaded);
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
        disposeModel();
        try {
          VRMUtils.deepDispose(loaded.scene);
        } catch (err) {
          console.warn('[vrm] failed-model deepDispose failed', err);
        }
        reportError('The loaded model has no visible bounds.', nextUrl);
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
      if (generation !== loadGeneration) {
        try {
          VRMUtils.deepDispose(loaded.scene);
        } catch (err) {
          console.warn('[vrm] stale-model deepDispose failed', err);
        }
        return;
      }

      removeCurrentScene();
      vrm = loaded;
      modelUrl = nextUrl;
      preparingModel = false;
      window.vrm = vrm;  // Expose for Playwright tests
      calibrationState = framing.calibration;
      baseDistance = framing.distance;
      modelCenter.copy(framing.center);
      modelBoundsCache = preciseBox;
      scene.add(vrm.scene);
      expressionOverridePolicy = normalizeExpressionOverrides(vrm);
      expressionConflictCache = measureExpressionConflicts(vrm);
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
      capabilities.expressionConflicts = expressionConflictCache;
      capabilities.expressionOverridePolicy = expressionOverridePolicy;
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
      if (preparingModel) {
        // A previous candidate cleared the old model's state while compiling;
        // remove the frozen scene instead of resuming it with stale globals.
        disposeModel();
      }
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

function captureModelRestPose(model) {
  const captured = {};
  if (!model || !model.humanoid) return captured;
  const humanBones = model.humanoid.humanBones || {};
  for (const boneName of Object.keys(humanBones)) {
    try {
      const node = model.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        console.warn('[vrm] rest capture: normalized bone missing:', boneName);
        continue;
      }
      const x = Number(node.rotation.x);
      const y = Number(node.rotation.y);
      const z = Number(node.rotation.z);
      captured[boneName] = {
        x: Number.isFinite(x) ? x : 0,
        y: Number.isFinite(y) ? y : 0,
        z: Number.isFinite(z) ? z : 0,
      };
    } catch (err) {
      console.warn('[vrm] rest capture bone error:', boneName, err);
    }
  }
  return captured;
}

function composeEffectiveRestPose(model, baseline, configured) {
  const effective = {};
  const missing = [];
  const names = new Set([
    ...Object.keys(baseline || {}),
    ...Object.keys(configured || {}),
  ]);
  for (const boneName of names) {
    let node = null;
    try {
      node = model && model.humanoid
        ? model.humanoid.getNormalizedBoneNode(boneName)
        : null;
    } catch (err) {
      console.warn('[vrm] rest pose bone error:', boneName, err);
    }
    const isConfigured = Object.prototype.hasOwnProperty.call(
      configured || {}, boneName,
    );
    if (!node) {
      if (isConfigured) missing.push(boneName);
      continue;
    }
    const base = (baseline && baseline[boneName]) || {};
    const delta = (configured && configured[boneName]) || {};
    const baseX = Number(base.x), baseY = Number(base.y), baseZ = Number(base.z);
    const offX = Number(delta.x), offY = Number(delta.y), offZ = Number(delta.z);
    effective[boneName] = {
      x: (Number.isFinite(baseX) ? baseX : 0) + (Number.isFinite(offX) ? offX : 0),
      y: (Number.isFinite(baseY) ? baseY : 0) + (Number.isFinite(offY) ? offY : 0),
      z: (Number.isFinite(baseZ) ? baseZ : 0) + (Number.isFinite(offZ) ? offZ : 0),
    };
  }
  return { effective, missing };
}

function rebuildEffectiveRestPose(model) {
  const composed = composeEffectiveRestPose(
    model, modelRestPose, restPose,
  );
  effectiveRestPose = composed.effective;
  if (composed.missing.length) {
    noteMissingBones('rest pose', composed.missing, { name: 'rest_pose' });
  }
  return composed;
}

function applyEffectiveRestPoseToModel(model) {
  if (!model || !model.humanoid) return 0;
  let applied = 0;
  for (const [boneName, stored] of Object.entries(effectiveRestPose)) {
    try {
      const node = model.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      node.rotation.x = stored.x;
      node.rotation.y = stored.y;
      node.rotation.z = stored.z;
      node.rotation.order = 'XYZ';
      applied += 1;
    } catch (err) {
      console.warn('[vrm] rest pose bone error:', boneName, err);
    }
  }
  return applied;
}

function cloneRestPoseMap(source) {
  const out = {};
  for (const [bone, axes] of Object.entries(source || {})) {
    out[bone] = {
      x: Number(axes && axes.x) || 0,
      y: Number(axes && axes.y) || 0,
      z: Number(axes && axes.z) || 0,
    };
  }
  return out;
}

function applyRestPose(bones) {
  if (!vrm || !vrm.humanoid) return;
  restPose = normalizeRestPose(bones);
  rebuildEffectiveRestPose(vrm);
  const applied = applyEffectiveRestPoseToModel(vrm);
  if (typeof vrm.humanoid.update === 'function') vrm.humanoid.update();
  console.log(
    '[vrm] rest pose applied:',
    applied,
    'effective bones; configured offsets:',
    Object.keys(restPose).length,
  );
}

// Inspection hooks for model-agnostic tests and diagnostics.
window.vrmRestPoseState = () => ({
  model_bones: Object.keys(modelRestPose).length,
  configured_bones: Object.keys(restPose).length,
  effective_bones: Object.keys(effectiveRestPose).length,
  model_url: modelRestInfo.url || '',
  captured: cloneRestPoseMap(modelRestPose),
  configured: cloneRestPoseMap(restPose),
  effective: cloneRestPoseMap(effectiveRestPose),
});
window.vrmPoseNotices = () => poseNotices.map((notice) => ({
  ...notice,
  missing_bones: [...notice.missing_bones],
}));
window.vrmModelState = () => ({
  generation: loadGeneration,
  loading: loadingModel,
  preparing: preparingModel,
  model_url: modelUrl || '',
  rest_baseline_bones: Object.keys(modelRestPose).length,
  rest_configured_bones: Object.keys(restPose).length,
  rest_effective_bones: Object.keys(effectiveRestPose).length,
  intent_bones: Object.keys(intentPose.bones),
  pose_active: Boolean(poseLayer),
  pose_name: poseLayer ? poseLayer.name : '',
  pose_weight: poseWeight,
  pose_managed_bones: [...poseManaged],
  hand_pose_bones: Object.keys(handPoseTarget),
  hand_managed_bones: [...handPoseManaged],
  active_clip: activeClipName,
  expression_overrides: {
    normalized: expressionOverridePolicy.normalized,
    expressions: [...expressionOverridePolicy.expressions],
  },
  auto_blink: autoBlinkEnabled,
});

// Step 16i: expression conflicts.  VRoid presets are combined morphs (for
// example Fcl_ALL_Joy contains eye-close and mouth-open shapes), so comparing
// morph *names* with blink/visemes misses the real conflict.  Instead, project
// each expression's morph deltas onto the blink and aa reference fields: 1.0
// means "as much eye closure as a full blink" or "as much mouth opening as a
// full aa".  This is measured from the loaded model, never a hard-coded name.
let expressionConflictCache = {};
let expressionOverridePolicy = { normalized: 0, expressions: [] };

function faceState() {
  const manager = vrm && vrm.expressionManager;
  if (!manager) return null;
  let eye = 0;
  let mouth = 0;
  for (const e of manager.expressions) {
    const conflict = expressionConflictCache[e.expressionName];
    if (!conflict) continue;
    eye += e.weight * conflict.eye;
    mouth += e.weight * conflict.mouth;
  }
  const closed = Math.max(0, Math.min(1, eye));
  return {
    eye_close: closed,
    eye_open: 1 - closed,
    mouth_open: Math.max(0, mouth),
  };
}

function clearPoseManagedExpressions() {
  const manager = vrm && vrm.expressionManager;
  if (manager) {
    for (const name of poseManagedExpressions) {
      manager.setValue(name, 0);
    }
  }
  poseManagedExpressions.clear();
}

function composeAndApplyExpressions() {
  if (!vrm) return;
  if (vrm.lookAt) {
    vrm.lookAt.yaw = intentPose.look_at.yaw || 0;
    vrm.lookAt.pitch = intentPose.look_at.pitch || 0;
  }

  const manager = vrm.expressionManager;
  if (!manager) return;

  // Clear every expression channel owned by any layer on the previous frame so
  // ending/switching a pose, clip, or fx action can never leave stale weights.
  for (const name of new Set([
    ...writtenExpressions,
    ...activeIntentExpressions,
    ...poseManagedExpressions,
  ])) {
    manager.setValue(name, 0);
  }
  writtenExpressions.clear();

  // Layer 1: base/mood emotion + procedural blink & lip-sync (from Python).
  const raw = {};
  for (const [name, weight] of Object.entries(intentPose.expressions)) {
    const w = Number(weight);
    if (Number.isFinite(w) && w > 0) raw[name] = (raw[name] || 0) + w;
  }

  // Layer 2: active pose timeline expressions (freshly scaled, never accumulated).
  if (poseLayer && poseWeight > 0) {
    for (const [name, weight] of Object.entries(poseCurrent.expressions || {})) {
      const w = Number(weight) * poseWeight;
      if (Number.isFinite(w) && w > 0) {
        raw[name] = Math.min(1, (raw[name] || 0) + w);
      }
    }
  }

  // Layer 3: direct/fx expression overrides (set_expression command).
  for (const [name, weight] of directExpressions.entries()) {
    const w = Number(weight);
    if (Number.isFinite(w) && w > 0) {
      raw[name] = Math.max(raw[name] || 0, Math.min(1, w));
    }
  }

  // Apply effective-output caps derived from the loaded model's morph conflict
  // matrix (no hardcoded per-model expression weights).
  const hasOverrideLayer = (poseLayer && poseWeight > 0) || directExpressions.size > 0;
  const finalWeights = applyEffectiveFaceCaps(raw, expressionConflictCache, {
    ...faceCaps,
    enforceCombined: hasOverrideLayer,
  });

  for (const [name, weight] of Object.entries(finalWeights)) {
    manager.setValue(name, weight);
    writtenExpressions.add(name);
  }
}

function applyLookAtAndExpressions() {
  composeAndApplyExpressions();
}

function restAxesFor(boneName) {
  return effectiveRestPose[boneName] || { x: 0, y: 0, z: 0 };
}

// Reset every bone the rest pose or the intent layer drives.  The clip mixer
// only writes bones its tracks mention; without this reset, multiply-adding
// the intent every frame would compound on any untouched bone.  It also gives
// the mixer a rest-pose "original state" to fade to/from, so a 0.25 s fade
// cannot blend toward a pose that already contains the intent (the Step 16c
// head-spin root cause).
function resetIntentBonesToRest() {
  if (!vrm || !vrm.humanoid) return;
  const names = new Set([
    ...Object.keys(effectiveRestPose),
    ...Object.keys(intentPose.bones),
    ...handPoseManaged,
    ...poseManaged,
  ]);
  for (const boneName of names) {
    const node = vrm.humanoid.getNormalizedBoneNode(boneName);
    if (!node) continue;
    const rest = restAxesFor(boneName);
    node.rotation.x = rest.x || 0;
    node.rotation.y = rest.y || 0;
    node.rotation.z = rest.z || 0;
    node.rotation.order = 'XYZ';
  }
}

function applyRestPoseBase() {
  resetIntentBonesToRest();
}

const intentEuler = new THREE.Euler(0, 0, 0, 'XYZ');
const intentQuat = new THREE.Quaternion();

function applyIntentAdditive() {
  for (const [boneName, offset] of Object.entries(intentPose.bones)) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        noteRuntimeMissingOnce('intent pose', boneName, 'intents');
        continue;
      }
      intentEuler.set(offset.x || 0, offset.y || 0, offset.z || 0, 'XYZ');
      intentQuat.setFromEuler(intentEuler);
      node.quaternion.multiply(intentQuat);
    } catch (err) {
      console.warn('[vrm] intent pose bone error:', boneName, err);
    }
  }
  // Expressions are composed once per rendered frame by the caller
  // (applyAnimatedFrame, after the pose layer) — not here.
}

// Step 16e: finger poses are data (config/vrm_hand_poses.json), already
// eased by the renderer.  They are additive like the intent layer, but skip
// any bone the active clip animates so clip and pose never fight.
function setHandPose(handPose) {
  handPoseTarget = {};
  if (!handPose || typeof handPose !== 'object') {
    lastHandMissingKey = '';
    return;
  }
  const missing = [];
  for (const [bone, axes] of Object.entries(handPose)) {
    if (!axes || typeof axes !== 'object') continue;
    if (vrm && vrm.humanoid) {
      let node = null;
      try {
        node = vrm.humanoid.getNormalizedBoneNode(bone);
      } catch (err) {
        console.warn('[vrm] hand pose lookup error:', bone, err);
      }
      if (!node) {
        missing.push(bone);
        continue;
      }
    }
    const copy = {};
    for (const axis of ['x', 'y', 'z']) {
      const value = Number(axes[axis]);
      if (Number.isFinite(value)) copy[axis] = value;
    }
    handPoseTarget[bone] = copy;
    handPoseManaged.add(bone);
  }
  if (missing.length) {
    const key = missing.slice().sort().join(',');
    if (key !== lastHandMissingKey) {
      noteMissingBones('hand pose', missing, { name: 'hand_pose' });
      lastHandMissingKey = key;
    }
  } else {
    lastHandMissingKey = '';
  }
}

function applyHandPose() {
  const entries = Object.entries(handPoseTarget);
  if (!entries.length || !vrm || !vrm.humanoid) return;
  for (const [boneName, offset] of entries) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        noteRuntimeMissingOnce('hand pose', boneName, 'hand_pose');
        continue;
      }
      if (activeClipTrackNodes && activeClipTrackNodes.has(node.name)) continue;
      let blend = 1;
      if (poseManaged.has(boneName)) {
        blend = Math.max(0, 1 - poseWeight);
        if (blend <= 0) continue;
      }
      intentEuler.set(
        (offset.x || 0) * blend,
        (offset.y || 0) * blend,
        (offset.z || 0) * blend,
        'XYZ',
      );
      intentQuat.setFromEuler(intentEuler);
      node.quaternion.multiply(intentQuat);
    } catch (err) {
      console.warn('[vrm] hand pose bone error:', boneName, err);
    }
  }
}

function easePose(name, u) {
  u = Math.max(0, Math.min(1, u));
  if (name === 'step') return u < 1 ? 0 : 1;
  if (name === 'ease_in') return u * u;
  if (name === 'ease_out') return 1 - (1 - u) * (1 - u);
  if (name === 'smooth') return u * u * (3 - 2 * u);
  return u;
}

function normalizePoseKeys(keys) {
  const out = [];
  for (const key of Array.isArray(keys) ? keys : []) {
    if (!key || typeof key !== 'object') continue;
    const t = Number(key.t);
    if (!Number.isFinite(t) || t < 0) continue;
    const bones = {};
    for (const [bone, axes] of Object.entries(key.bones || {})) {
      if (!axes || typeof axes !== 'object') continue;
      const copy = {};
      for (const axis of ['x', 'y', 'z']) {
        const value = Number(axes[axis]);
        if (Number.isFinite(value)) copy[axis] = value;
      }
      bones[bone] = copy;
    }
    const expressions = {};
    for (const [name, raw] of Object.entries(key.expressions || {})) {
      const weight = Number(raw);
      if (Number.isFinite(weight)) {
        expressions[name] = Math.max(0, Math.min(1, weight));
      }
    }
    const gaze = { yaw: 0, pitch: 0 };
    for (const axis of ['yaw', 'pitch']) {
      const value = Number((key.gaze || {})[axis]);
      if (Number.isFinite(value)) gaze[axis] = Math.max(-1, Math.min(1, value));
    }
    out.push({
      t,
      ease: ['linear', 'smooth', 'ease_in', 'ease_out', 'step'].includes(key.ease)
        ? key.ease
        : 'smooth',
      bones,
      expressions,
      gaze,
    });
  }
  out.sort((a, b) => a.t - b.t);
  return out;
}

function filterPoseKeysForModel(keys) {
  if (!vrm || !vrm.humanoid) return { keys, missing: [] };
  const missing = new Set();
  const filtered = [];
  for (const key of keys) {
    const bones = {};
    for (const [boneName, axes] of Object.entries(key.bones || {})) {
      let node = null;
      try {
        node = vrm.humanoid.getNormalizedBoneNode(boneName);
      } catch (err) {
        console.warn('[vrm] pose timeline lookup error:', boneName, err);
      }
      if (!node) {
        missing.add(boneName);
        continue;
      }
      bones[boneName] = axes;
    }
    filtered.push({ ...key, bones });
  }
  return { keys: filtered, missing: [...missing] };
}

function samplePoseKeys(keys, t) {
  if (!keys.length) return { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
  if (t <= keys[0].t) {
    return {
      bones: keys[0].bones,
      expressions: keys[0].expressions,
      gaze: keys[0].gaze,
    };
  }
  const last = keys[keys.length - 1];
  if (t >= last.t) {
    return { bones: last.bones, expressions: last.expressions, gaze: last.gaze };
  }
  let index = 0;
  for (let i = 0; i < keys.length - 1; i += 1) {
    if (keys[i].t <= t && t <= keys[i + 1].t) {
      index = i;
      break;
    }
  }
  const a = keys[index];
  const b = keys[index + 1];
  const span = b.t - a.t || 1;
  const u = easePose(b.ease, (t - a.t) / span);
  const bones = {};
  const boneNames = new Set([...Object.keys(a.bones), ...Object.keys(b.bones)]);
  for (const bone of boneNames) {
    const from = a.bones[bone] || { x: 0, y: 0, z: 0 };
    const to = b.bones[bone] || { x: 0, y: 0, z: 0 };
    const axes = {};
    for (const axis of ['x', 'y', 'z']) {
      const left = Number(from[axis] || 0);
      const right = Number(to[axis] || 0);
      axes[axis] = left + (right - left) * u;
    }
    bones[bone] = axes;
  }
  const expressions = {};
  for (const name of new Set([
    ...Object.keys(a.expressions),
    ...Object.keys(b.expressions),
  ])) {
    const left = Number(a.expressions[name] || 0);
    const right = Number(b.expressions[name] || 0);
    expressions[name] = left + (right - left) * u;
  }
  return {
    bones,
    expressions,
    gaze: {
      yaw: a.gaze.yaw + (b.gaze.yaw - a.gaze.yaw) * u,
      pitch: a.gaze.pitch + (b.gaze.pitch - a.gaze.pitch) * u,
    },
  };
}

function playPoseTimeline(command) {
  const normalizedKeys = normalizePoseKeys(command.keys);
  if (!normalizedKeys.length) {
    stopPose(true);
    return;
  }
  const poseName = String(command.name || '');
  const filtered = filterPoseKeysForModel(normalizedKeys);
  const keys = filtered.keys;
  if (filtered.missing.length) {
    noteMissingBones('pose timeline', filtered.missing, {
      name: poseName || 'pose',
    });
  }
  const loopsRaw = Number(command.loops ?? 1);
  const loops = Number.isFinite(loopsRaw) && loopsRaw > 0 ? loopsRaw : 1;
  const fadeInMs = Math.max(0, Number(command.fade_in_ms ?? 250));
  const fadeOutMs = Math.max(0, Number(command.fade_out_ms ?? 250));
  poseLayer = {
    name: poseName,
    keys,
    duration: keys[keys.length - 1].t,
    elapsed: 0,
    loops,
    speed: Math.max(0.05, Number(command.speed ?? 1)),
    maxSpeed: Math.max(1, Number(command.max_speed ?? 540)),
    fadeInMs,
    fadeOutMs,
    target: 1,
  };
  // Clear any expression channels owned by a previously active pose before
  // starting the replacement timeline.
  clearPoseManagedExpressions();
  poseManaged = new Set(poseManaged);
  for (const key of keys) {
    for (const bone of Object.keys(key.bones)) poseManaged.add(bone);
    for (const expr of Object.keys(key.expressions || {})) {
      poseManagedExpressions.add(expr);
    }
  }
  poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
  poseLastDegrees = null;
  poseWeight = fadeInMs > 0 ? 0 : 1;
  sendEvent('pose_started', { name: poseLayer.name, duration: poseLayer.duration });
}

function stopPose(immediate = false) {
  if (!poseLayer) {
    poseWeight = 0;
    clearPoseManagedExpressions();
    return;
  }
  if (immediate) {
    poseLayer = null;
    poseWeight = 0;
    poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
    poseLastDegrees = null;
    clearPoseManagedExpressions();
    sendEvent('pose_stopped', {});
    return;
  }
  poseLayer.target = 0;
  if (!poseLayer.fadeOutMs) {
    poseLayer = null;
    poseWeight = 0;
    poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
    poseLastDegrees = null;
    clearPoseManagedExpressions();
    sendEvent('pose_stopped', {});
  }
}

function limitPoseStep(previous, next, dt, maxSpeedDegS) {
  if (!previous || dt <= 0) return next;
  const limit = maxSpeedDegS * dt;
  let largest = 0;
  for (const [bone, axes] of Object.entries(next)) {
    const before = previous[bone] || {};
    for (const axis of ['x', 'y', 'z']) {
      largest = Math.max(
        largest,
        Math.abs(Number(axes[axis] || 0) - Number(before[axis] || 0)),
      );
    }
  }
  if (largest <= limit || largest === 0) return next;
  const scale = limit / largest;
  const out = {};
  for (const [bone, axes] of Object.entries(next)) {
    const before = previous[bone] || {};
    out[bone] = {};
    for (const axis of ['x', 'y', 'z']) {
      const a = Number(before[axis] || 0);
      out[bone][axis] = a + (Number(axes[axis] || 0) - a) * scale;
    }
  }
  return out;
}

function updatePoseLayer(dt) {
  if (!poseLayer) return;
  const layer = poseLayer;
  layer.elapsed += Math.max(0, dt) * layer.speed;
  if (layer.duration > 0 && layer.elapsed > layer.duration) {
    if (layer.loops === Infinity || layer.loops > 1) {
      if (Number.isFinite(layer.loops)) layer.loops -= 1;
      layer.elapsed %= layer.duration;
    } else {
      layer.elapsed = layer.duration;
      layer.target = 0;
    }
  }
  const sample = samplePoseKeys(layer.keys, layer.elapsed);
  sample.bones = limitPoseStep(
    poseLastDegrees, sample.bones, Math.max(0, dt), layer.maxSpeed,
  );
  poseLastDegrees = sample.bones;
  poseCurrent = sample;

  const tau = (layer.target > poseWeight ? layer.fadeInMs : layer.fadeOutMs) / 1000;
  if (tau <= 0) {
    poseWeight = layer.target;
  } else {
    const alpha = 1 - Math.exp(-Math.max(0, dt) / tau);
    poseWeight += (layer.target - poseWeight) * alpha;
  }
  if (layer.target === 0 && poseWeight <= 0.002) {
    poseLayer = null;
    poseWeight = 0;
    poseCurrent = { bones: {}, expressions: {}, gaze: { yaw: 0, pitch: 0 } };
    poseLastDegrees = null;
    clearPoseManagedExpressions();
    sendEvent('pose_stopped', {});
  }
}

function applyPoseLayer(dt) {
  if (!vrm || !vrm.humanoid || !poseLayer) return;
  const layer = poseLayer;
  updatePoseLayer(dt);
  if (!poseLayer || poseWeight <= 0) return;
  for (const [boneName, degrees] of Object.entries(poseCurrent.bones)) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        noteRuntimeMissingOnce('pose timeline', boneName, layer.name || 'pose');
        continue;
      }
      const scale = poseWeight * Math.PI / 180;
      node.rotation.x += Number(degrees.x || 0) * scale;
      node.rotation.y += Number(degrees.y || 0) * scale;
      node.rotation.z += Number(degrees.z || 0) * scale;
      node.rotation.order = 'XYZ';
    } catch (err) {
      console.warn('[vrm] pose timeline bone error:', boneName, err);
    }
  }
}

function applyPoseGazeOverrides() {
  if (!poseLayer || poseWeight <= 0 || !vrm) return;
  if (vrm.lookAt) {
    const toRad = POSE_GAZE_SCALE_RAD * poseWeight;
    const yaw = Number(vrm.lookAt.yaw || 0) * (1 - poseWeight)
      + poseCurrent.gaze.yaw * toRad;
    const pitch = Number(vrm.lookAt.pitch || 0) * (1 - poseWeight)
      + poseCurrent.gaze.pitch * toRad;
    vrm.lookAt.yaw = yaw;
    vrm.lookAt.pitch = pitch;
  }
}

function clipTrackNodeNames(clip) {
  const names = new Set();
  for (const track of clip.tracks || []) {
    const dot = track.name.lastIndexOf('.');
    names.add(dot >= 0 ? track.name.slice(0, dot) : track.name);
  }
  return names;
}

function applyPoseFrame(dt) {
  if (!vrm || !vrm.humanoid) return;

  const names = new Set([
    ...Object.keys(effectiveRestPose),
    ...Object.keys(intentPose.bones),
    ...handPoseManaged,
    ...poseManaged,
  ]);
  for (const boneName of names) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      const rest = effectiveRestPose[boneName] || { x: 0, y: 0, z: 0 };
      const offset = intentPose.bones[boneName] || { x: 0, y: 0, z: 0 };
      node.rotation.x = (rest.x || 0) + (offset.x || 0);
      node.rotation.y = (rest.y || 0) + (offset.y || 0);
      node.rotation.z = (rest.z || 0) + (offset.z || 0);
      node.rotation.order = 'XYZ';
    } catch (err) {
      console.warn('[vrm] pose frame bone error:', boneName, err);
    }
  }
  applyHandPose();
  applyPoseLayer(dt);
  composeAndApplyExpressions();
  applyPoseGazeOverrides();
}

function applyAnimatedFrame(dt) {
  if (!vrm || !vrm.humanoid) return;
  // Order is deliberate: rest pose is the floor, the VRMA clip plays over it,
  // and the director's procedural intents are added on top of the clip.
  applyRestPoseBase();
  if (animationMixer) animationMixer.update(dt);
  applyIntentAdditive();
  applyHandPose();
  applyPoseLayer(dt);
  composeAndApplyExpressions();
  applyPoseGazeOverrides();
}

function headAnglesRelativeToChest() {
  if (!vrm || !vrm.humanoid) return null;
  const head = vrm.humanoid.getNormalizedBoneNode('head');
  const chest = vrm.humanoid.getNormalizedBoneNode('chest')
    || vrm.humanoid.getNormalizedBoneNode('upperChest');
  if (!head || !chest) return null;
  vrm.scene.updateMatrixWorld(true);
  head.getWorldQuaternion(headWorldQuat);
  chest.getWorldQuaternion(chestWorldQuat);
  relativeQuat.copy(chestWorldQuat).invert().multiply(headWorldQuat);
  relativeEuler.setFromQuaternion(relativeQuat, 'YXZ');
  return {
    yaw: THREE.MathUtils.radToDeg(relativeEuler.y),
    pitch: THREE.MathUtils.radToDeg(relativeEuler.x),
    roll: THREE.MathUtils.radToDeg(relativeEuler.z),
  };
}

// Step 16c final clamp: compose clips + intents first, then cap the head/neck
// chain's world orientation relative to the chest.  The Python intent map
// cannot see a clip's head keys, and the clip fade used to square the intent
// for a frame; this bounds the visible result either way.
function clampHeadRelativeToChest() {
  if (!vrm || !vrm.humanoid) return;
  const head = vrm.humanoid.getNormalizedBoneNode('head');
  const chest = vrm.humanoid.getNormalizedBoneNode('chest')
    || vrm.humanoid.getNormalizedBoneNode('upperChest');
  if (!head || !chest || !head.parent) return;
  head.updateWorldMatrix(true, false);
  chest.updateWorldMatrix(true, false);
  head.getWorldQuaternion(headWorldQuat);
  chest.getWorldQuaternion(chestWorldQuat);
  relativeQuat.copy(chestWorldQuat).invert().multiply(headWorldQuat);
  relativeEuler.setFromQuaternion(relativeQuat, 'YXZ');
  const yaw = THREE.MathUtils.radToDeg(relativeEuler.y);
  const pitch = THREE.MathUtils.radToDeg(relativeEuler.x);
  const clampedYaw = clampNumber(yaw, -HEAD_YAW_LIMIT_DEG, HEAD_YAW_LIMIT_DEG);
  const clampedPitch = clampNumber(pitch, -HEAD_PITCH_LIMIT_DEG, HEAD_PITCH_LIMIT_DEG);
  if (clampedYaw === yaw && clampedPitch === pitch) return;
  relativeEuler.set(
    THREE.MathUtils.degToRad(clampedPitch),
    THREE.MathUtils.degToRad(clampedYaw),
    relativeEuler.z,
    'YXZ',
  );
  relativeQuat.setFromEuler(relativeEuler);
  desiredWorldQuat.copy(chestWorldQuat).multiply(relativeQuat);
  head.parent.getWorldQuaternion(parentWorldQuat).invert();
  head.quaternion.copy(parentWorldQuat).multiply(desiredWorldQuat).normalize();
}

function clampArmJoints() {
  if (!vrm || !vrm.humanoid) return;
  for (const side of ['left', 'right']) {
    for (const joint of ['UpperArm', 'LowerArm', 'Hand']) {
      const node = vrm.humanoid.getNormalizedBoneNode(side + joint);
      if (!node) continue;
      const limits = ARM_JOINT_LIMITS[joint];
      const e = node.rotation;
      const x = clampNumber(e.x, -THREE.MathUtils.degToRad(limits.x), THREE.MathUtils.degToRad(limits.x));
      const y = clampNumber(e.y, -THREE.MathUtils.degToRad(limits.y), THREE.MathUtils.degToRad(limits.y));
      const z = clampNumber(e.z, -THREE.MathUtils.degToRad(limits.z), THREE.MathUtils.degToRad(limits.z));
      if (x !== e.x || y !== e.y || z !== e.z) {
        armClampEuler.set(x, y, z, 'XYZ');
        node.quaternion.setFromEuler(armClampEuler);
      }
    }
  }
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
      activeClipTrackNodes = null;
    }
  }, 300);
  sendEvent('clip_finished', { name });
}

async function playClip(command) {
  const name = String(command.name || '');
  const loops = Math.max(0, Math.floor(Number(command.loops ?? 1)));
  const url = resolveModelUrl(command.url || '');
  const requestedVrm = vrm;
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
  if (!vrm || vrm !== requestedVrm) {
    console.warn('[vrm] clip skipped: model changed while loading', name);
    return;
  }

  const missing = new Set();
  for (const bone of animation.humanoidTracks.rotation.keys()) {
    if (!vrm.humanoid.getNormalizedBoneNode(bone)) missing.add(bone);
  }
  for (const bone of animation.humanoidTracks.translation.keys()) {
    if (!vrm.humanoid.getNormalizedBoneNode(bone)) missing.add(bone);
  }
  if (missing.size) {
    noteMissingBones('clip', [...missing], { name });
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
  // Capture the rest pose as the mixer's "original state" before the action
  // activates.  Otherwise a fade blends toward the last intent-added pose and
  // the additive layer visibly doubles the head turn (Step 16c diagnosis).
  resetIntentBonesToRest();
  action.reset();
  action.setEffectiveTimeScale(1);
  action.setEffectiveWeight(1);
  action.clampWhenFinished = true;
  if (loops <= 1) action.setLoop(THREE.LoopOnce, 1);
  else action.setLoop(THREE.LoopRepeat, loops);

  const previous = activeClipAction && activeClipAction !== action
    ? activeClipAction
    : null;
  if (clipFadeTimer) {
    clearTimeout(clipFadeTimer);
    clipFadeTimer = 0;
  }
  activeClipAction = action;
  activeClipName = name;
  activeClipTrackNodes = clipTrackNodeNames(clip);
  if (previous) {
    // Cross-fade the two actions so their weights sum to 1 for the whole
    // transition; the mixer then never falls back to its original state.
    action.play();
    action.crossFadeFrom(previous, 0.25, false);
    window.setTimeout(() => {
      if (activeClipAction !== previous) previous.stop();
    }, 320);
  } else {
    // The authored clips start at identity, so a first-frame weight of 1 has
    // no visible pop and avoids the <1 weight "blend to original" path.
    action.play();
  }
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
      activeClipTrackNodes = null;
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
      setHandPose(command.hand_pose);
      break;
    case 'set_mood':
      console.debug('[vrm] mood', command.mood);
      break;
    case 'set_expression': {
      const exprName = String(command.name || '');
      const rawWeight = command.weight ?? 1.0;
      const weight = Number.isFinite(Number(rawWeight))
        ? Math.max(0, Math.min(1, Number(rawWeight)))
        : 0;
      if (exprName) {
        if (weight > 0) directExpressions.set(exprName, weight);
        else directExpressions.delete(exprName);
        if (vrm && vrm.expressionManager) {
          vrm.expressionManager.setValue(exprName, weight);
          if (weight > 0) writtenExpressions.add(exprName);
        }
      }
      break;
    }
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
      setView(
        command.yaw, command.pitch, command.zoom,
        command.pan_x, command.pan_y, command.pan_z, command.ease_ms,
      );
      requestAnimationFrame(reportModelBounds);
      break;
    case 'zoom_at':
      zoomAt(command.x, command.y, command.steps);
      break;
    case 'view_preset':
      applyViewPreset(String(command.name || 'full_body'));
      break;
    case 'play_clip':
      playClip(command);
      break;
    case 'stop_clip':
      stopClip();
      break;
    case 'play_pose_timeline':
      playPoseTimeline(command);
      break;
    case 'stop_pose':
      stopPose(Boolean(command.immediate));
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
    case 'set_lighting':
      applyLighting(command);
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
  stepViewTween(now);
  const poseStart = perfEnabled ? performance.now() : 0;
  let updateEnd = poseStart;
  let renderEnd = poseStart;
  if (!preparingModel) {
    if (activeClipAction) applyAnimatedFrame(dt);
    else applyPoseFrame(dt);
    clampHeadRelativeToChest();
    clampArmJoints();
    const poseEnd = perfEnabled ? performance.now() : 0;
    if (vrm) vrm.update(dt);
    updateEnd = perfEnabled ? performance.now() : poseEnd;
    renderer.render(scene, camera);
    renderEnd = perfEnabled ? performance.now() : updateEnd;
    if (vrm) captureSilhouette(now);
    if (perfEnabled) {
      perfWindow.applyMs += poseEnd - poseStart;
      perfWindow.updateMs += updateEnd - poseEnd;
      perfWindow.renderMs += renderEnd - updateEnd;
    }
  } else {
    // Hold the old scene still while the replacement model's shaders compile;
    // its state was cleared before its rest baseline was captured.
    renderer.render(scene, camera);
    renderEnd = perfEnabled ? performance.now() : poseStart;
  }
  if (perfEnabled) {
    perfWindow.frames += 1;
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
window.vrmLightingState = () => ({
  ...lightingState,
  key_position: keyLight.position.toArray(),
  key_color: `#${keyLight.color.getHexString()}`,
});
window.vrmSetLighting = applyLighting;
window.vrmPlayPoseTimeline = playPoseTimeline;
window.vrmStopPose = stopPose;
window.vrmPoseState = () => ({
  active: Boolean(poseLayer),
  weight: poseWeight,
  elapsed: poseLayer ? poseLayer.elapsed : 0,
  name: poseLayer ? poseLayer.name : '',
  bones: poseManaged.size,
});
window.vrmCapabilities = () => {
  if (!vrm) return null;
  const capabilities = modelCapabilities(vrm);
  capabilities.calibration = calibrationState;
  return capabilities;
};
window.vrmCalibration = () => calibrationState;
window.vrmExpressionConflicts = () => ({ ...expressionConflictCache });
window.vrmExpressionOverridePolicy = () => ({ ...expressionOverridePolicy });
window.vrmFaceState = faceState;
window.vrmFaceCaps = () => ({ ...faceCaps });
window.vrmSetFaceCaps = (next = {}) => {
  if (!next || typeof next !== 'object') return { ...faceCaps };
  const merged = { ...faceCaps };
  for (const key of ['eyeCloseMax', 'mouthOpenMax', 'speakingMouthBudget', 'visemeSumMax']) {
    if (key in next && Number.isFinite(Number(next[key]))) {
      merged[key] = Math.max(0, Math.min(1, Number(next[key])));
    }
  }
  faceCaps = merged;
  return { ...faceCaps };
};
window.vrmExpressionOwnership = () => ({
  intent: [...activeIntentExpressions],
  pose: [...poseManagedExpressions],
  direct: Object.fromEntries(directExpressions.entries()),
  written: [...writtenExpressions],
});
window.vrmApplyFace = (weights) => {
  const manager = vrm && vrm.expressionManager;
  if (!manager) return null;
  manager.resetValues();
  writtenExpressions.clear();
  directExpressions.clear();
  for (const [name, weight] of Object.entries(weights || {})) {
    const w = Number(weight) || 0;
    manager.setValue(name, w);
    if (w > 0) writtenExpressions.add(name);
  }
  manager.update();
  return faceState();
};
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
window.vrmViewState = () => ({ ...viewState });
window.vrmSilhouette = () => (silhouetteLast ? { ...silhouetteLast } : null);
window.vrmSilhouetteCapture = (force = true) => {
  const result = captureSilhouette(performance.now(), force !== false);
  return silhouetteReadPending || result;
};
window.vrmSilhouetteStats = () => ({
  ...silhouetteStats,
  averageMs: silhouetteStats.captures
    ? silhouetteStats.totalMs / silhouetteStats.captures
    : 0,
  averageReadbackMs: silhouetteStats.captures
    ? silhouetteStats.totalReadbackMs / silhouetteStats.captures
    : 0,
});
window.vrmSetSilhouetteEnabled = setSilhouetteEnabled;
window.vrmHeadAngles = () => headAnglesRelativeToChest();
window.vrmHandPose = () => JSON.parse(JSON.stringify(handPoseTarget));
window.vrmArmAngles = () => {
  if (!vrm || !vrm.humanoid) return null;
  const out = {};
  for (const side of ['left', 'right']) {
    for (const joint of ['UpperArm', 'LowerArm', 'Hand']) {
      const node = vrm.humanoid.getNormalizedBoneNode(side + joint);
      if (!node) continue;
      out[side + joint] = [node.rotation.x, node.rotation.y, node.rotation.z]
        .map((v) => THREE.MathUtils.radToDeg(v));
    }
  }
  return out;
};
window.vrmProjectBone = (name) => {
  if (!vrm || !vrm.humanoid) return null;
  const node = vrm.humanoid.getNormalizedBoneNode(name);
  if (!node) return null;
  const width = canvas.clientWidth || window.innerWidth || 1;
  const height = canvas.clientHeight || window.innerHeight || 1;
  const point = node.getWorldPosition(new THREE.Vector3()).project(camera);
  return {
    x: (point.x * 0.5 + 0.5) * width,
    y: (-point.y * 0.5 + 0.5) * height,
    z: point.z,
  };
};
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
