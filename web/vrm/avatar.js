/*
 * Step 10 VRM web renderer skeleton.
 *
 * The page has no Evelyn logic: it loads a VRM, frames it, updates three-vrm,
 * and speaks the JSON protocol over QWebChannel.  Intent/mood/gesture mapping
 * arrives in later Phase 2 steps.
 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

const canvas = document.getElementById('vrm-canvas');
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

const camera = new THREE.PerspectiveCamera(30, 1, 0.05, 100);
camera.position.set(0, 1.35, 2.6);
camera.lookAt(0, 1.0, 0);

try {
  renderer = new THREE.WebGLRenderer({
    canvas,
    alpha: true,
    antialias: true,
    premultipliedAlpha: true,
  });
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
} catch (err) {
  rendererError = err;
  reportError('WebGL is unavailable; cannot render the VRM.', err.message || String(err));
}

scene.add(new THREE.HemisphereLight(0xffffff, 0x555566, 2.2));
const keyLight = new THREE.DirectionalLight(0xffffff, 2.0);
keyLight.position.set(1.5, 3.0, 2.5);
scene.add(keyLight);
const fillLight = new THREE.DirectionalLight(0xffffff, 0.7);
fillLight.position.set(-2.0, 1.5, -1.0);
scene.add(fillLight);

const loader = new GLTFLoader();
loader.register((parser) => new VRMLoaderPlugin(parser));

function sizeRenderer(width, height) {
  const w = Math.max(1, Math.floor(width));
  const h = Math.max(1, Math.floor(height));
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  if (renderer) renderer.setSize(w, h, false);
}

function frameModel(model) {
  model.scene.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(model.scene);
  if (box.isEmpty()) {
    reportError('The loaded model has no visible bounds.');
    return;
  }

  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const fov = THREE.MathUtils.degToRad(camera.fov);
  const fitHeight = (size.y * 0.56) / Math.tan(fov / 2);
  const fitWidth = (size.x * 0.58) /
    (Math.tan(fov / 2) * Math.max(camera.aspect, 0.01));
  const distance = Math.max(fitHeight, fitWidth, 1.0) * 1.35;

  camera.position.set(center.x, center.y, center.z + distance);
  camera.lookAt(center.x, center.y, center.z);
  camera.near = Math.max(distance / 100.0, 0.01);
  camera.far = Math.max(distance * 10.0, 10.0);
  camera.updateProjectionMatrix();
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

  return {
    metaVersion: String(meta.metaVersion || ''),
    title: String(meta.title || ''),
    humanoidBones: bones,
    expressions,
    hasLookAt: Boolean(model.lookAt),
    springBoneCount,
    height,
  };
}

function disposeModel() {
  if (!vrm) return;
  restPose = {};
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
  disposeModel();
  const rawPath = command.url || command.path || '';
  modelUrl = resolveModelUrl(rawPath);
  if (!modelUrl) {
    reportError('load_model was called without a path.');
    return;
  }

  sendEvent('frame_info', { fps: 0, width: window.innerWidth, height: window.innerHeight });
  loader.load(
    modelUrl,
    (gltf) => {
      const loaded = gltf.userData.vrm;
      if (!loaded) {
        reportError('The file loaded but contains no VRM data.', modelUrl);
        return;
      }

      vrm = loaded;
      window.vrm = vrm;  // Expose for Playwright tests
      if (vrm.meta && String(vrm.meta.metaVersion) === '0') {
        VRMUtils.rotateVRM0(vrm);
      }
      vrm.scene.traverse((object) => {
        object.frustumCulled = false;
      });
      scene.add(vrm.scene);
      frameModel(vrm);
      sendEvent('loaded', { capabilities: modelCapabilities(vrm) });
    },
    (event) => {
      if (event && event.total) {
        console.debug(
          '[vrm] loading',
          Math.round(100 * event.loaded / event.total),
          '%',
        );
      }
    },
    (error) => {
      reportError(
        'Could not load the VRM file.',
        error && error.message ? error.message : String(error),
      );
    },
  );
}

// Apply rest pose + intent offsets as BASE before vrm.update() each frame.
// Uses normalized bones (not raw) so humanoid.update() doesn't overwrite.
function applyRestPose(bones) {
  if (!vrm || !vrm.humanoid) return;
  restPose = {};
  for (const [boneName, axes] of Object.entries(bones || {})) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) {
        console.debug('[vrm] rest_pose: normalized bone not found:', boneName);
        continue;
      }
      const stored = { x: 0, y: 0, z: 0 };
      if (typeof axes.x === 'number') stored.x = axes.x;
      if (typeof axes.y === 'number') stored.y = axes.y;
      if (typeof axes.z === 'number') stored.z = axes.z;
      restPose[boneName] = stored;
      node.rotation.x = stored.x;
      node.rotation.y = stored.y;
      node.rotation.z = stored.z;
      node.rotation.order = 'XYZ';
    } catch (err) {
      console.warn('[vrm] rest_pose bone error:', boneName, err);
    }
  }
  console.log('[vrm] rest pose stored:', Object.keys(restPose).length, 'bones');
}

function applyRestPoseFrame() {
  if (!vrm || !vrm.humanoid) return;
  for (const [boneName, axes] of Object.entries(restPose)) {
    try {
      const node = vrm.humanoid.getNormalizedBoneNode(boneName);
      if (!node) continue;
      node.rotation.x = axes.x;
      node.rotation.y = axes.y;
      node.rotation.z = axes.z;
      node.rotation.order = 'XYZ';
    } catch (err) {
      // silent; already warned on first apply
    }
  }
}

function handleGesture(name, args) {
  switch (name) {
    case 'rest_pose':
      applyRestPose(args.bones || {});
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

  switch (command.type) {
    case 'load_model':
      loadModel(command);
      break;
    case 'set_intents':
      // Step 12 maps these to bones/lookAt.  Keep the skeleton non-op for now.
      console.debug('[vrm] intents', command.additive || {}, command.override || {});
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
      break;
    case 'set_fps':
      targetFps = Math.max(1, Math.min(240, command.fps));
      break;
    case 'dispose':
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
  applyRestPoseFrame();
  if (vrm) vrm.update(dt);
  renderer.render(scene, camera);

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
    frames = 0;
    lastInfoAt = now;
  }
}

window.addEventListener('resize', () => {
  sizeRenderer(window.innerWidth, window.innerHeight);
});

// Expose for Playwright tests
window.vrm = null;
window.handleCommand = handleCommand;

sizeRenderer(window.innerWidth, window.innerHeight);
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
