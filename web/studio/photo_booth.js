// Step 22: Photo Booth mode runtime.
//
// This module is intentionally layered on the existing Studio page: it shares
// Studio's WebGL renderer, model loader, semantic pose engine and pose
// timeline playback, plus the main VRM page's view math and expression
// conflict measurement.  It does not author poses, animations or expressions.
import * as THREE from 'three';
import { createVRMAnimationClip } from '@pixiv/three-vrm-animation';
import {
  DEFAULT_VIEW,
  VIEW_TWEEN_MS,
  clampViewObject,
  tweenViewState,
  orbitView,
  panView,
  zoomView,
  presetViewTarget,
  updateViewBasis,
  computeViewTarget,
  placeCameraForView,
} from '../vrm/view_engine.js';
import {
  ASPECT_PRESETS,
  VIDEO_MAX_SECONDS,
  captureDimensions,
  coverRect,
  detectVideoSupport,
  formatClock,
  recordingElapsedSeconds,
} from './photo_booth_utils.js';

const SWATCHES = [
  { name: 'Slate', color: '#1b2030', light: false },
  { name: 'Cream', color: '#f4efe6', light: true },
  { name: 'Mint', color: '#cfe8dc', light: true },
];
const EMPTY_MOOD = Object.freeze({});
const MOOD_STATUS_WARN = 'hint warn';

export function createPhotoBooth(ctx) {
  const { canvas, renderer, scene, camera, state } = ctx;
  const $ = (id) => document.getElementById(id);
  const deg2rad = THREE.MathUtils.degToRad;
  const clamp01 = (value) => Math.max(0, Math.min(1, Number(value) || 0));
  const tempEuler = new THREE.Euler(0, 0, 0, 'XYZ');
  const tempQuat = new THREE.Quaternion();
  const viewDirection = new THREE.Vector3(0, 0, 1);
  const viewRight = new THREE.Vector3(1, 0, 0);
  const viewUp = new THREE.Vector3(0, 1, 0);
  const viewTarget = new THREE.Vector3(0, 1, 0);

  let active = false;
  let activeTab = 'pose';
  let catalog = null;
  let catalogPromise = null;
  let catalogError = '';
  let frame = null;
  let viewState = { ...DEFAULT_VIEW };
  let viewTween = null;
  let drag = null;

  const gesture = { name: '' };
  const clip = {
    name: '',
    pendingName: '',
    mixer: null,
    action: null,
    requestId: 0,
    animationCache: new Map(),
    pendingLoads: new Map(),
  };
  const mood = {
    name: 'idle',
    pendingName: '',
    targetExpressions: {},
    targetBones: {},
    currentExpressions: {},
    currentBones: {},
    crossfadeK: 4.9,
    requestId: 0,
  };
  const bg = {
    mode: 'color',
    image: null,
    objectUrl: '',
    name: '',
  };
  let capturePreset = 'native';
  let lastCapture = null;
  const video = {
    support: detectVideoSupport(window),
    recording: false,
    finishing: false,
    recorder: null,
    stream: null,
    chunks: [],
    startedAt: 0,
    capTimer: 0,
    uiTimer: 0,
    cancelRequested: false,
    stopReason: '',
    error: '',
    usedMimeType: '',
    message: '',
    lastResult: null,
  };

  // ---------------------------------------------------------------------
  // DOM / tabs / view controls

  function activateTab(name) {
    activeTab = name;
    for (const tab of document.querySelectorAll('.booth-tab')) {
      const selected = tab.dataset.tab === name;
      tab.classList.toggle('active', selected);
      tab.setAttribute('aria-selected', selected ? 'true' : 'false');
    }
    for (const panel of document.querySelectorAll('.booth-tab-panel')) {
      panel.classList.toggle('active', panel.dataset.panel === name);
    }
  }

  function buildSwatches() {
    const host = $('booth-swatches');
    if (!host) return;
    host.textContent = '';
    for (const swatch of SWATCHES) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'swatch';
      button.dataset.color = swatch.color;
      button.style.background = swatch.color;
      button.title = `${swatch.name} ${swatch.color}`;
      const label = document.createElement('span');
      label.textContent = swatch.name;
      if (swatch.light) label.style.color = '#1b2030';
      button.appendChild(label);
      button.addEventListener('click', () => setColorBackground(swatch.color));
      host.appendChild(button);
    }
  }

  function bindDom() {
    for (const tab of document.querySelectorAll('.booth-tab')) {
      tab.addEventListener('click', () => activateTab(tab.dataset.tab));
    }
    for (const button of document.querySelectorAll('#booth-view-buttons [data-view]')) {
      button.addEventListener('click', () => setViewPreset(button.dataset.view));
    }
    $('booth-stop-pose').addEventListener('click', stopPose);
    $('booth-aspect').addEventListener('change', () => {
      capturePreset = $('booth-aspect').value || 'native';
    });
    $('booth-screenshot').addEventListener('click', () => {
      try {
        capturePhoto();
      } catch (err) {
        ctx.setStatus(`Photo failed: ${err.message}`);
      }
    });
    $('booth-record').addEventListener('click', () => {
      if (video.recording || video.finishing) stopRecording('Stopped by user');
      else startRecording();
    });
    $('booth-bg-image').addEventListener('change', (event) => {
      const file = event.target.files?.[0];
      event.target.value = '';
      handleBackgroundUpload(file);
    });
    $('booth-bg-use-image').addEventListener('click', () => {
      if (!bg.image) return;
      bg.mode = 'image';
      applyBackground();
      renderBackgroundUi();
      ctx.setStatus(`Background image: ${bg.name}`);
    });
    $('booth-bg-remove').addEventListener('click', removeBackgroundImage);

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('pointercancel', onPointerUp);
    canvas.addEventListener('lostpointercapture', onPointerUp);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    canvas.addEventListener('dblclick', onDoubleClick);
    canvas.addEventListener('contextmenu', onContextMenu);
    window.addEventListener('beforeunload', onBeforeUnload);
    buildSwatches();
  }

  function onBeforeUnload() {
    cancelRecording();
    if (bg.objectUrl) {
      URL.revokeObjectURL(bg.objectUrl);
      bg.objectUrl = '';
    }
    if (video.lastResult?.url) URL.revokeObjectURL(video.lastResult.url);
  }

  // ---------------------------------------------------------------------
  // Catalog (gestures, VRMA clips, mood lists) from the local Python server

  function ensureCatalog() {
    if (catalog) {
      renderCatalog();
      return Promise.resolve(catalog);
    }
    if (catalogPromise) return catalogPromise;
    setCatalogMessage('Loading gesture, clip and mood library...');
    catalogPromise = ctx.api('/api/photo_booth')
      .then((data) => {
        catalog = data || {};
        catalogError = '';
        renderCatalog();
        return catalog;
      })
      .catch((err) => {
        catalogError = err.message || String(err);
        catalogPromise = null;
        setCatalogMessage(`Could not load Photo Booth catalog: ${catalogError}`);
        return null;
      });
    return catalogPromise;
  }

  function setCatalogMessage(message) {
    const gestureHost = $('booth-gesture-list');
    const clipHost = $('booth-clip-list');
    const moodHost = $('booth-mood-list');
    for (const host of [gestureHost, clipHost, moodHost]) {
      if (!host) continue;
      host.textContent = '';
      const note = document.createElement('p');
      note.className = 'hint';
      note.textContent = message;
      host.appendChild(note);
    }
  }

  function renderCatalog() {
    if (!catalog) return;
    const gestureHost = $('booth-gesture-list');
    const clipHost = $('booth-clip-list');
    const moodHost = $('booth-mood-list');
    gestureHost.textContent = '';
    clipHost.textContent = '';
    moodHost.textContent = '';

    const gestures = catalog.gestures || [];
    if (!gestures.length) {
      const note = document.createElement('p');
      note.className = 'hint';
      note.textContent = 'No gestures in assets/poses/gestures/manifest.json.';
      gestureHost.appendChild(note);
    }
    for (const entry of gestures) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'booth-pose-item';
      button.dataset.gesture = entry.name;
      const title = document.createElement('strong');
      title.textContent = entry.display_name || entry.name;
      const detail = document.createElement('span');
      const duration = Number(entry.duration) > 0 ? ` - ${Number(entry.duration).toFixed(1)} s` : '';
      detail.textContent = `${entry.name}${duration}`;
      button.append(title, detail);
      button.title = entry.description || `Play gesture ${entry.name}`;
      button.addEventListener('click', () => toggleGesture(entry.name));
      gestureHost.appendChild(button);
    }

    const clips = catalog.clips || [];
    if (!clips.length) {
      const note = document.createElement('p');
      note.className = 'hint';
      note.textContent = 'No VRMA clips in assets/animations/manifest.json.';
      clipHost.appendChild(note);
    }
    for (const entry of clips) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'booth-chip';
      button.dataset.clip = entry.name;
      button.textContent = entry.label || entry.name;
      button.title = `Play VRMA clip ${entry.name}${entry.tags?.length ? ` (${entry.tags.join(', ')})` : ''}`;
      button.addEventListener('click', () => toggleClip(entry.name));
      clipHost.appendChild(button);
    }

    const moods = catalog.moods || [];
    for (const entry of moods) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'booth-chip';
      button.dataset.mood = entry.name;
      button.textContent = entry.name;
      button.title = moodDescription(entry);
      button.addEventListener('click', () => toggleMood(entry.name));
      moodHost.appendChild(button);
    }
    updatePoseUi();
    updateMoodAvailability();
    updateMoodUi();
  }

  function moodDescription(entry) {
    const expressions = Object.entries(entry.expressions || {})
      .map(([name, value]) => `${name} ${Number(value).toFixed(2)}`)
      .join(', ');
    const intents = Object.entries(entry.intents || {})
      .map(([name, value]) => `${name} ${Number(value).toFixed(2)}`)
      .join(', ');
    const parts = [];
    if (expressions) parts.push(`expressions: ${expressions}`);
    if (intents) parts.push(`intents: ${intents}`);
    return parts.length ? `Mood ${entry.name} - ${parts.join('; ')}` : `Mood ${entry.name}`;
  }

  function updateMoodAvailability() {
    if (!catalog) return;
    const available = new Set(state.expressionNames || []);
    const loaded = Boolean(state.vrm);
    for (const button of document.querySelectorAll('#booth-mood-list [data-mood]')) {
      const entry = (catalog.moods || []).find((item) => item.name === button.dataset.mood);
      if (!entry) continue;
      const missing = Object.keys(entry.expressions || {}).filter((name) => !available.has(name));
      const unavailable = loaded && missing.length > 0;
      button.disabled = unavailable;
      if (unavailable) {
        button.title = `Mood ${entry.name} needs expression preset(s): ${missing.join(', ')}`;
      } else {
        button.title = moodDescription(entry);
      }
    }
  }

  // ---------------------------------------------------------------------
  // Pose / gesture / VRMA clip playback

  function updatePoseUi() {
    if (!catalog) return;
    for (const button of document.querySelectorAll('#booth-gesture-list [data-gesture]')) {
      button.classList.toggle('active', gesture.name === button.dataset.gesture);
    }
    for (const button of document.querySelectorAll('#booth-clip-list [data-clip]')) {
      button.classList.toggle(
        'active',
        clip.name === button.dataset.clip || clip.pendingName === button.dataset.clip,
      );
    }
    const status = $('booth-pose-status');
    if (!status) return;
    if (gesture.name) {
      const entry = (catalog.gestures || []).find((item) => item.name === gesture.name);
      status.textContent = `Playing gesture: ${entry?.display_name || gesture.name}`;
    } else if (clip.pendingName) {
      status.textContent = `Loading clip: ${clip.pendingName}`;
    } else if (clip.name) {
      const entry = (catalog.clips || []).find((item) => item.name === clip.name);
      status.textContent = `Playing clip: ${entry?.label || clip.name}`;
    } else {
      status.textContent = 'Nothing playing';
    }
  }

  function stopGestureState() {
    if (gesture.name) ctx.stopGesture();
    gesture.name = '';
  }

  async function toggleGesture(name) {
    if (!active || !catalog) return;
    if (gesture.name === name) {
      stopPose();
      return;
    }
    const entry = (catalog.gestures || []).find((item) => item.name === name);
    if (!entry) return;
    clip.requestId += 1;
    clip.pendingName = '';
    stopClipPlayback();
    gesture.name = '';
    ctx.clearPose();
    if (!ctx.startGesture(entry.timeline, name)) {
      updatePoseUi();
      ctx.setStatus(`Could not play gesture ${name}`);
      return;
    }
    gesture.name = name;
    updatePoseUi();
    ctx.setStatus(`Photo Booth gesture: ${entry.display_name || name}`);
  }

  function loadClipAnimation(entry) {
    if (clip.animationCache.has(entry.url)) {
      return Promise.resolve(clip.animationCache.get(entry.url));
    }
    if (clip.pendingLoads.has(entry.url)) return clip.pendingLoads.get(entry.url);
    const promise = new Promise((resolve, reject) => {
      ctx.loader.load(
        entry.url,
        (gltf) => {
          const animations = gltf.userData?.vrmAnimations || [];
          const animation = animations[0];
          if (!animation) {
            reject(new Error('the file contains no VRM animation'));
            return;
          }
          clip.animationCache.set(entry.url, animation);
          resolve(animation);
        },
        undefined,
        (error) => reject(new Error(error?.message || String(error))),
      );
    });
    clip.pendingLoads.set(entry.url, promise);
    promise.catch(() => clip.pendingLoads.delete(entry.url));
    return promise;
  }

  function stopClipPlayback() {
    if (clip.action) {
      try {
        clip.action.stop();
      } catch (err) {
        console.debug('[photo booth] action stop', err);
      }
    }
    if (clip.mixer) {
      try {
        clip.mixer.stopAllAction();
      } catch (err) {
        console.debug('[photo booth] mixer stop', err);
      }
    }
    clip.action = null;
    clip.mixer = null;
    clip.name = '';
  }

  async function toggleClip(name) {
    if (!active || !catalog) return;
    if (clip.name === name && clip.action) {
      stopPose();
      return;
    }
    if (clip.pendingName === name) {
      clip.requestId += 1;
      clip.pendingName = '';
      updatePoseUi();
      return;
    }
    const entry = (catalog.clips || []).find((item) => item.name === name);
    if (!entry) return;
    stopGestureState();
    stopClipPlayback();
    ctx.clearPose();
    const requestId = ++clip.requestId;
    clip.pendingName = name;
    updatePoseUi();
    ctx.setStatus(`Loading clip ${entry.label || name}...`);
    try {
      const animation = await loadClipAnimation(entry);
      if (!active || requestId !== clip.requestId || !state.vrm) return;
      const clipObject = createVRMAnimationClip(animation, state.vrm);
      if (!clipObject || !clipObject.tracks?.length) {
        throw new Error('the clip has no tracks for this model');
      }
      const mixer = new THREE.AnimationMixer(state.vrm.scene);
      const action = mixer.clipAction(clipObject);
      action.loop = THREE.LoopRepeat;
      action.clampWhenFinished = false;
      action.enabled = true;
      action.setEffectiveWeight(1);
      action.play();
      clip.mixer = mixer;
      clip.action = action;
      clip.name = name;
      clip.pendingName = '';
      updatePoseUi();
      ctx.setStatus(`Photo Booth clip: ${entry.label || name}`);
    } catch (err) {
      if (requestId === clip.requestId) {
        clip.pendingName = '';
        updatePoseUi();
        ctx.setStatus(`Could not play clip ${entry.label || name}: ${err.message}`);
      }
    }
  }

  function stopPose() {
    clip.requestId += 1;
    clip.pendingName = '';
    stopClipPlayback();
    gesture.name = '';
    ctx.clearPose();
    updatePoseUi();
    ctx.setStatus('Photo Booth pose cleared');
  }

  // ---------------------------------------------------------------------
  // Moods: server-side Python mapping is the single source of truth

  function resetMoodData() {
    mood.requestId += 1;
    mood.name = 'idle';
    mood.pendingName = '';
    mood.targetExpressions = {};
    mood.targetBones = {};
    mood.currentExpressions = {};
    mood.currentBones = {};
  }

  function cleanWeights(raw) {
    const out = {};
    if (!raw || typeof raw !== 'object') return out;
    for (const [name, value] of Object.entries(raw)) {
      const weight = clamp01(value);
      if (weight > 1e-6) out[name] = weight;
    }
    return out;
  }

  function cleanBones(raw) {
    const out = {};
    if (!raw || typeof raw !== 'object') return out;
    for (const [name, axes] of Object.entries(raw)) {
      if (!axes || typeof axes !== 'object') continue;
      const x = Number(axes.x) || 0;
      const y = Number(axes.y) || 0;
      const z = Number(axes.z) || 0;
      if (Math.abs(x) + Math.abs(y) + Math.abs(z) > 1e-6) out[name] = { x, y, z };
    }
    return out;
  }

  function easeWeights(current, target, alpha) {
    const out = {};
    const names = new Set([...Object.keys(current), ...Object.keys(target)]);
    for (const name of names) {
      const cur = Number(current[name]) || 0;
      const tgt = Number(target[name]) || 0;
      const value = cur + (tgt - cur) * alpha;
      if (Math.abs(value) < 1e-6 && Math.abs(tgt) < 1e-6) continue;
      out[name] = value;
    }
    return out;
  }

  function easeBones(current, target, alpha) {
    const out = {};
    const names = new Set([...Object.keys(current), ...Object.keys(target)]);
    for (const name of names) {
      const cur = current[name] || { x: 0, y: 0, z: 0 };
      const tgt = target[name] || { x: 0, y: 0, z: 0 };
      const x = (Number(cur.x) || 0) + ((Number(tgt.x) || 0) - (Number(cur.x) || 0)) * alpha;
      const y = (Number(cur.y) || 0) + ((Number(tgt.y) || 0) - (Number(cur.y) || 0)) * alpha;
      const z = (Number(cur.z) || 0) + ((Number(tgt.z) || 0) - (Number(cur.z) || 0)) * alpha;
      const mag = Math.abs(x) + Math.abs(y) + Math.abs(z);
      const tgtMag = Math.abs(Number(tgt.x) || 0) + Math.abs(Number(tgt.y) || 0) + Math.abs(Number(tgt.z) || 0);
      if (mag < 1e-6 && tgtMag < 1e-6) continue;
      out[name] = { x, y, z };
    }
    return out;
  }

  function updateMoodUi() {
    if (catalog) {
      for (const button of document.querySelectorAll('#booth-mood-list [data-mood]')) {
        button.classList.toggle('active', mood.name === button.dataset.mood && !mood.pendingName);
      }
    }
    const status = $('booth-mood-status');
    if (!status) return;
    if (mood.pendingName) status.textContent = `Applying mood: ${mood.pendingName}`;
    else status.textContent = `Current mood: ${mood.name || 'idle'}`;
  }

  function toggleMood(name) {
    if (name === mood.name && name !== 'idle' && !mood.pendingName) {
      return applyMood('idle');
    }
    return applyMood(name);
  }

  function applyMood(name) {
    if (!catalog) return Promise.resolve(null);
    const wanted = String(name || '').trim().toLowerCase();
    const entry = (catalog.moods || []).find((item) => item.name === wanted);
    if (!entry) {
      ctx.setStatus(`Unknown mood: ${name}`);
      return Promise.resolve(null);
    }
    if (wanted !== 'idle' && state.vrm) {
      const available = new Set(state.expressionNames || []);
      const missing = Object.keys(entry.expressions || {}).filter((item) => !available.has(item));
      if (missing.length) {
        ctx.setStatus(`Mood ${wanted} needs expression preset(s): ${missing.join(', ')}`);
        return Promise.resolve(null);
      }
    }
    const requestId = ++mood.requestId;
    mood.pendingName = wanted;
    updateMoodUi();
    ctx.setStatus(`Applying mood ${wanted}...`);
    return ctx.api('/api/photo_booth/mood', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mood: wanted,
        conflicts: state.expressionConflicts || {},
        expressions: state.expressionNames || [],
        humanoid_bones: state.humanoidNames || [],
        has_lookat: Boolean(state.vrm?.lookAt),
      }),
    }).then((result) => {
      if (!active || requestId !== mood.requestId) return null;
      mood.name = result.mood || wanted;
      mood.pendingName = '';
      const k = Number(result.crossfade_k);
      mood.crossfadeK = Number.isFinite(k) && k > 0 ? k : 4.9;
      mood.targetExpressions = cleanWeights(result.pose?.expressions);
      mood.targetBones = cleanBones(result.pose?.bones);
      updateMoodUi();
      ctx.setStatus(`Photo Booth mood: ${mood.name}`);
      return result;
    }).catch((err) => {
      if (requestId === mood.requestId) {
        mood.pendingName = '';
        updateMoodUi();
        ctx.setStatus(`Could not apply mood ${wanted}: ${err.message}`);
      }
      return null;
    });
  }

  function advanceMood(dt) {
    const step = Math.max(0, Number(dt) || 0);
    if (step <= 0) return;
    const alpha = 1 - Math.exp(-mood.crossfadeK * step);
    mood.currentExpressions = easeWeights(
      mood.currentExpressions,
      mood.targetExpressions,
      alpha,
    );
    mood.currentBones = easeBones(mood.currentBones, mood.targetBones, alpha);
  }

  function applyMoodFrame() {
    if (!state.vrm) return;
    const humanoid = state.vrm.humanoid;
    if (humanoid) {
      for (const [boneName, axes] of Object.entries(mood.currentBones)) {
        const x = Number(axes.x) || 0;
        const y = Number(axes.y) || 0;
        const z = Number(axes.z) || 0;
        if (Math.abs(x) + Math.abs(y) + Math.abs(z) < 1e-5) continue;
        const node = humanoid.getNormalizedBoneNode(boneName);
        if (!node) continue;
        tempEuler.set(deg2rad(x), deg2rad(y), deg2rad(z), 'XYZ');
        tempQuat.setFromEuler(tempEuler);
        node.quaternion.multiply(tempQuat);
      }
    }
    const manager = state.vrm.expressionManager;
    if (manager) {
      for (const [name, weight] of Object.entries(mood.currentExpressions)) {
        if (weight <= 1e-5) continue;
        if (!(state.expressionNames || []).includes(name)) continue;
        const current = Number(manager.getValue(name) || 0);
        manager.setValue(name, clamp01(current + weight));
      }
    }
  }

  // Called from Studio's applyModelPose() after its base pose/expressions are
  // written.  The clip mixer writes over the base bones first; the mood layer
  // is then multiplied on top, matching the main renderer's layer order.
  function applyFrameLayers(dt = 0) {
    if (clip.action && clip.mixer) {
      try {
        clip.mixer.update(Math.max(0, Number(dt) || 0));
      } catch (err) {
        console.warn('[photo booth] mixer update failed', err);
        stopClipPlayback();
        updatePoseUi();
      }
    }
    if (!active) return;
    advanceMood(dt);
    applyMoodFrame();
  }

  // ---------------------------------------------------------------------
  // Camera / framing: shared view math from web/vrm/view_engine.js

  function boneWorld(name) {
    if (!state.vrm?.humanoid) return null;
    const node = state.vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) return null;
    state.vrm.scene.updateMatrixWorld(true);
    return node.getWorldPosition(new THREE.Vector3());
  }

  function computePhotoFrame() {
    if (!state.vrm) return null;
    const vrm = state.vrm;
    vrm.scene.updateMatrixWorld(true);
    const box = new THREE.Box3().setFromObject(vrm.scene);
    if (box.isEmpty()) return null;
    const size = box.getSize(new THREE.Vector3());
    const boundsCenter = box.getCenter(new THREE.Vector3());
    const head = boneWorld('head');
    const hips = boneWorld('hips');
    let top;
    let bottom;
    let centerX;
    let centerZ;
    if (head && hips && Number.isFinite(head.y) && Number.isFinite(hips.y) && head.y > hips.y) {
      const torso = head.y - hips.y;
      top = head.y + torso * 0.18;
      bottom = hips.y - torso * 1.85;
      centerX = boundsCenter.x;
      centerZ = boundsCenter.z;
    } else {
      top = box.max.y;
      bottom = box.min.y;
      centerX = boundsCenter.x;
      centerZ = boundsCenter.z;
    }
    const verticalSpan = Math.max(top - bottom, size.y * 0.7, 0.1);
    const horizontalSpan = Math.max(size.x, size.z, verticalSpan * 0.5);
    const fov = deg2rad(camera.fov);
    const fitHeight = (verticalSpan * 0.56) / Math.tan(fov / 2);
    const fitWidth = (horizontalSpan * 0.58) /
      (Math.tan(fov / 2) * Math.max(camera.aspect, 0.01));
    const distance = Math.max(fitHeight, fitWidth, 1.0) * 1.35;
    return {
      center: new THREE.Vector3(centerX, (top + bottom) / 2, centerZ),
      baseDistance: distance,
    };
  }

  function applyPhotoView() {
    if (!frame || !state.vrm) return;
    updateViewBasis(viewState, viewDirection, viewRight, viewUp);
    computeViewTarget(
      viewState,
      frame.center,
      frame.baseDistance,
      viewDirection,
      viewRight,
      viewUp,
      viewTarget,
    );
    placeCameraForView(camera, viewState, viewTarget, frame.baseDistance, viewDirection);
  }

  function framePhotoModel() {
    frame = computePhotoFrame();
    if (!frame) {
      frame = {
        center: new THREE.Vector3(0, 1, 0),
        baseDistance: 2.6,
      };
    }
    viewState = { ...DEFAULT_VIEW };
    viewTween = null;
    applyPhotoView();
    updateViewReadout();
  }

  function updateViewReadout() {
    const host = $('booth-view-readout');
    if (!host) return;
    host.textContent =
      `Yaw ${viewState.yaw.toFixed(1)} deg - Pitch ${viewState.pitch.toFixed(1)} deg - ` +
      `Zoom ${viewState.zoom.toFixed(2)}x - ` +
      `Pan ${viewState.panX.toFixed(3)}, ${viewState.panY.toFixed(3)}, ${viewState.panZ.toFixed(3)}`;
  }

  function startViewTween(target) {
    const to = clampViewObject({ ...viewState, ...target });
    viewTween = {
      from: { ...viewState },
      to,
      start: performance.now(),
      duration: VIEW_TWEEN_MS,
    };
    return to;
  }

  function stepViewTween(now) {
    if (!viewTween) return;
    const elapsed = now - viewTween.start;
    const t = Math.min(1, Math.max(0, elapsed / viewTween.duration));
    const k = t * t * (3 - 2 * t);
    viewState = tweenViewState(viewTween.from, viewTween.to, k);
    applyPhotoView();
    if (t >= 1) {
      viewState = { ...viewTween.to };
      viewTween = null;
    }
  }

  function setViewPreset(name) {
    if (!active) return null;
    if (!frame) framePhotoModel();
    let target;
    if (name === 'reset') {
      target = { ...DEFAULT_VIEW };
    } else {
      state.vrm?.scene.updateMatrixWorld(true);
      target = presetViewTarget(name, {
        state: viewState,
        head: boneWorld('head'),
        neck: boneWorld('neck'),
        hips: boneWorld('hips'),
        leftHand: boneWorld('leftHand'),
        rightHand: boneWorld('rightHand'),
        center: frame.center,
        baseDistance: frame.baseDistance,
        cameraAspect: camera.aspect,
        fovDeg: camera.fov,
      });
    }
    startViewTween(target);
    updateViewReadout();
    const label = name === 'reset' ? 'Reset view' : name.replace(/_/g, ' ');
    ctx.setStatus(`Photo Booth view: ${label}`);
    return { ...target };
  }

  function resetView() {
    return setViewPreset('reset');
  }

  function onPointerDown(event) {
    if (!active) return;
    const pan = event.button === 1 || event.button === 2 || (event.button === 0 && event.shiftKey);
    const orbit = event.button === 0 && !event.shiftKey;
    if (!pan && !orbit) return;
    event.preventDefault();
    viewTween = null;
    drag = {
      mode: pan ? 'pan' : 'orbit',
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch (err) {
      console.debug('[photo booth] pointer capture', err);
    }
  }

  function onPointerMove(event) {
    if (!active || !drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    drag.x = event.clientX;
    drag.y = event.clientY;
    if (!dx && !dy) return;
    if (drag.mode === 'orbit') {
      viewState = orbitView(viewState, dx, dy);
    } else {
      viewState = panView(
        viewState,
        dx,
        dy,
        canvas.clientHeight || 1,
        camera.fov,
      );
    }
    applyPhotoView();
    updateViewReadout();
    event.preventDefault();
  }

  function onPointerUp(event) {
    if (!drag || (event?.pointerId !== undefined && event.pointerId !== drag.id)) return;
    const id = drag.id;
    drag = null;
    try {
      if (canvas.hasPointerCapture?.(id)) canvas.releasePointerCapture(id);
    } catch (err) {
      console.debug('[photo booth] release pointer capture', err);
    }
  }

  function onWheel(event) {
    if (!active) return;
    event.preventDefault();
    const steps = -Number(event.deltaY || 0) / 100;
    if (!Number.isFinite(steps) || Math.abs(steps) < 1e-6) return;
    viewTween = null;
    viewState = zoomView(viewState, steps);
    applyPhotoView();
    updateViewReadout();
  }

  function onDoubleClick(event) {
    if (!active) return;
    event.preventDefault();
    resetView();
  }

  function onContextMenu(event) {
    if (active) event.preventDefault();
  }

  // ---------------------------------------------------------------------
  // Background layer: solid color or uploaded image behind transparent canvas

  function currentBackgroundColor() {
    const value = ctx.getBgColor?.();
    return /^#[0-9a-fA-F]{6}$/.test(String(value || '')) ? value : '#1b2030';
  }

  function applyBackground() {
    if (!active) return;
    const backdrop = $('photo-backdrop');
    const color = currentBackgroundColor();
    if (bg.mode === 'image' && bg.image && bg.objectUrl) {
      if (backdrop) {
        backdrop.style.backgroundImage = `url("${bg.objectUrl}")`;
        backdrop.classList.remove('hidden');
      }
      scene.background = null;
      // The WebGL canvas must be transparent so the CSS image layer and the
      // uploaded image composited into captures stay visible behind the model.
      renderer.setClearColor(0x000000, 0);
      renderer.setClearAlpha(0);
    } else {
      if (backdrop) {
        backdrop.classList.add('hidden');
        backdrop.style.backgroundImage = '';
      }
      renderer.setClearColor(0x000000, 1);
      scene.background = new THREE.Color(color);
      renderer.setClearAlpha(1);
    }
  }

  function renderBackgroundUi() {
    const color = currentBackgroundColor().toLowerCase();
    for (const button of document.querySelectorAll('#booth-swatches .swatch')) {
      button.classList.toggle(
        'active',
        bg.mode === 'color' && String(button.dataset.color).toLowerCase() === color,
      );
    }
    const useButton = $('booth-bg-use-image');
    const removeButton = $('booth-bg-remove');
    const status = $('booth-bg-status');
    const hasImage = Boolean(bg.image);
    useButton?.classList.toggle('hidden', !hasImage || bg.mode === 'image');
    removeButton?.classList.toggle('hidden', !hasImage);
    if (status) {
      if (bg.mode === 'image' && hasImage) {
        status.textContent = `Image background: ${bg.name}`;
        status.classList.remove('warn');
      } else if (hasImage) {
        status.textContent = `Solid color ${color}. Uploaded image "${bg.name}" ready.`;
        status.classList.remove('warn');
      } else {
        status.textContent = `Solid color background ${color}.`;
        status.classList.remove('warn');
      }
    }
  }

  function setColorBackground(color) {
    if (ctx.setBgColor) ctx.setBgColor(color);
    else if ($('bg-color')) $('bg-color').value = color;
    bg.mode = 'color';
    applyBackground();
    renderBackgroundUi();
    if (active) ctx.setStatus(`Photo Booth background: solid ${color}`);
  }

  function onTopbarColorChange() {
    if (!active) return;
    bg.mode = 'color';
    applyBackground();
    renderBackgroundUi();
  }

  function handleBackgroundUpload(file) {
    if (!file) return;
    if (!String(file.type || '').startsWith('image/')) {
      ctx.setStatus('Background must be an image file');
      return;
    }
    if (file.size > 15 * 1024 * 1024) {
      ctx.setStatus('Background image is too large (15 MB max)');
      return;
    }
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      if (bg.objectUrl) URL.revokeObjectURL(bg.objectUrl);
      bg.image = img;
      bg.objectUrl = url;
      bg.name = file.name || 'uploaded image';
      bg.mode = 'image';
      applyBackground();
      renderBackgroundUi();
      ctx.setStatus(`Photo Booth background: ${bg.name}`);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      ctx.setStatus('Could not decode that background image');
    };
    img.src = url;
  }

  function removeBackgroundImage() {
    if (bg.objectUrl) URL.revokeObjectURL(bg.objectUrl);
    bg.image = null;
    bg.objectUrl = '';
    bg.name = '';
    bg.mode = 'color';
    applyBackground();
    renderBackgroundUi();
    ctx.setStatus('Background image removed');
  }

  // ---------------------------------------------------------------------
  // PNG capture: client-side offscreen canvas crop + download

  function capturePhoto() {
    if (!state.vrm) {
      ctx.setStatus('Load a model before taking a photo');
      return null;
    }
    const presetId = $('booth-aspect')?.value || 'native';
    capturePreset = presetId;
    const preset = ASPECT_PRESETS[presetId] || ASPECT_PRESETS.native;
    // Keep the existing screenshot render/read pattern: render synchronously
    // and read the current canvas rather than resizing the live viewport.
    renderer.render(scene, camera);
    const source = renderer.domElement;
    const dims = captureDimensions(source.width, source.height, presetId);
    const hasImage = bg.mode === 'image' && bg.image &&
      bg.image.complete && bg.image.naturalWidth > 0;
    let dataUrl;
    if (!dims.cropped && !hasImage && preset.ratio == null) {
      dataUrl = source.toDataURL('image/png');
    } else {
      const out = document.createElement('canvas');
      out.width = dims.width;
      out.height = dims.height;
      const context = out.getContext('2d');
      if (!context) throw new Error('2D canvas is unavailable');
      if (hasImage) {
        context.fillStyle = currentBackgroundColor();
        context.fillRect(0, 0, dims.width, dims.height);
        const cover = coverRect(
          bg.image.naturalWidth,
          bg.image.naturalHeight,
          dims.width,
          dims.height,
        );
        context.drawImage(bg.image, cover.dx, cover.dy, cover.dw, cover.dh);
      }
      context.drawImage(
        source,
        dims.crop.sx,
        dims.crop.sy,
        dims.crop.sw,
        dims.crop.sh,
        0,
        0,
        dims.width,
        dims.height,
      );
      dataUrl = out.toDataURL('image/png');
    }
    const filename = `photo_booth_${presetId}_${Date.now()}.png`;
    const link = document.createElement('a');
    link.download = filename;
    link.href = dataUrl;
    link.click();
    const result = {
      dataUrl,
      width: dims.width,
      height: dims.height,
      preset: presetId,
      filename,
      usedBackgroundImage: hasImage,
      cropped: dims.cropped,
    };
    lastCapture = result;
    ctx.setStatus(`Photo saved (${presetId}, ${dims.width}x${dims.height})`);
    return result;
  }

  // ---------------------------------------------------------------------
  // WebM video: canvas.captureStream + MediaRecorder, 15 s hard cap

  function setVideoMessage(message, warn = false) {
    video.message = message || '';
    const status = $('booth-video-status');
    if (!status) return;
    status.textContent = video.message;
    status.classList.toggle('warn', Boolean(warn));
  }

  function updateVideoUi() {
    const button = $('booth-record');
    const status = $('booth-video-status');
    if (!button) return;
    if (!video.support.supported) {
      button.disabled = true;
      button.textContent = 'Video unavailable';
      button.title = video.support.reason;
      if (status) {
        status.textContent = `Video disabled: ${video.support.reason}`;
        status.classList.add('warn');
      }
      return;
    }
    button.disabled = video.finishing;
    if (video.recording) {
      button.textContent = video.finishing ? 'Finishing...' : 'Stop recording';
      button.title = video.finishing
        ? 'Finishing the WebM download...'
        : 'Stop and save the WebM recording';
    } else {
      button.textContent = 'Start recording';
      button.title =
        `Records ${video.support.mimeType} via canvas.captureStream + MediaRecorder ` +
        `(${VIDEO_MAX_SECONDS} s max)`;
    }
    if (status && !video.message) {
      status.textContent = `Ready (${video.support.mimeType}) - ${VIDEO_MAX_SECONDS} s max`;
      status.classList.remove('warn');
    }
  }

  function updateRecordingIndicator(now = performance.now()) {
    const indicator = $('recording-indicator');
    const text = $('recording-text');
    if (!indicator || !text) return;
    if (!video.recording && !video.finishing) {
      indicator.classList.add('hidden');
      return;
    }
    indicator.classList.remove('hidden');
    if (video.finishing) {
      const elapsed = recordingElapsedSeconds(video.startedAt, now);
      text.textContent = `REC saving... ${formatClock(elapsed)} / ${formatClock(VIDEO_MAX_SECONDS)}`;
      return;
    }
    const elapsed = recordingElapsedSeconds(video.startedAt, now);
    text.textContent = `REC ${formatClock(elapsed)} / ${formatClock(VIDEO_MAX_SECONDS)}`;
  }

  function hideRecordingIndicator() {
    $('recording-indicator')?.classList.add('hidden');
  }

  function startRecording() {
    if (!active) return null;
    if (!video.support.supported) {
      setVideoMessage(`Video disabled: ${video.support.reason}`, true);
      updateVideoUi();
      return null;
    }
    if (video.recording || video.finishing) return null;
    let stream = null;
    try {
      stream = renderer.domElement.captureStream(30);
    } catch (err) {
      stream = null;
      video.support = {
        supported: false,
        mimeType: '',
        reason: `canvas.captureStream() failed: ${err.message}`,
      };
      setVideoMessage(`Video disabled: ${video.support.reason}`, true);
      updateVideoUi();
      return null;
    }
    if (!stream) {
      video.support = {
        supported: false,
        mimeType: '',
        reason: 'canvas.captureStream() returned no stream.',
      };
      setVideoMessage(`Video disabled: ${video.support.reason}`, true);
      updateVideoUi();
      return null;
    }
    let recorder = null;
    try {
      recorder = new MediaRecorder(stream, {
        mimeType: video.support.mimeType,
        videoBitsPerSecond: 6_000_000,
      });
    } catch (err) {
      try {
        recorder = new MediaRecorder(stream);
      } catch (err2) {
        try {
          stream.getTracks().forEach((track) => track.stop());
        } catch (stopErr) {
          console.debug('[photo booth] stop stream', stopErr);
        }
        setVideoMessage(`Could not start MediaRecorder: ${err2.message}`, true);
        updateVideoUi();
        return null;
      }
    }
    video.stream = stream;
    video.recorder = recorder;
    video.chunks = [];
    video.cancelRequested = false;
    video.stopReason = '';
    video.error = '';
    video.usedMimeType = recorder.mimeType || video.support.mimeType || 'video/webm';
    recorder.addEventListener('dataavailable', (event) => {
      if (video.recorder !== recorder) return;
      if (event.data && event.data.size > 0) video.chunks.push(event.data);
    });
    recorder.addEventListener('error', (event) => {
      if (video.recorder !== recorder) return;
      video.error = event?.error?.message || 'MediaRecorder error';
      console.error('[photo booth] MediaRecorder error', event?.error || event);
    });
    // A cancelled recorder's stop event may arrive after the user has already
    // started a new take or left Photo Booth; only the current recorder may
    // finalize the shared video state.
    recorder.addEventListener('stop', () => {
      if (video.recorder === recorder) finalizeRecording();
    });
    try {
      recorder.start(250);
    } catch (err) {
      try {
        stream.getTracks().forEach((track) => track.stop());
      } catch (stopErr) {
        console.debug('[photo booth] stop stream', stopErr);
      }
      video.recorder = null;
      video.stream = null;
      setVideoMessage(`Could not start recording: ${err.message}`, true);
      updateVideoUi();
      return null;
    }
    video.recording = true;
    video.finishing = false;
    video.startedAt = performance.now();
    setVideoMessage(`Recording (${video.usedMimeType}) - ${VIDEO_MAX_SECONDS} s max`);
    updateVideoUi();
    updateRecordingIndicator();
    if (video.uiTimer) window.clearInterval(video.uiTimer);
    video.uiTimer = window.setInterval(
      () => updateRecordingIndicator(performance.now()),
      200,
    );
    if (video.capTimer) window.clearTimeout(video.capTimer);
    video.capTimer = window.setTimeout(
      () => stopRecording(`${VIDEO_MAX_SECONDS} second limit reached`),
      VIDEO_MAX_SECONDS * 1000,
    );
    ctx.setStatus('Photo Booth recording started');
    return { mimeType: video.usedMimeType, maxSeconds: VIDEO_MAX_SECONDS };
  }

  function stopRecording(reason = 'Stopped') {
    if (!video.recording || video.finishing || !video.recorder) return;
    video.finishing = true;
    video.stopReason = reason;
    if (video.capTimer) {
      window.clearTimeout(video.capTimer);
      video.capTimer = 0;
    }
    updateVideoUi();
    updateRecordingIndicator();
    const recorder = video.recorder;
    if (recorder.state !== 'inactive') {
      try {
        recorder.stop();
      } catch (err) {
        console.warn('[photo booth] recorder stop failed', err);
        finalizeRecording();
      }
    } else {
      finalizeRecording();
    }
  }

  function finalizeRecording() {
    if (!video.recording && !video.finishing) return null;
    const cancelled = video.cancelRequested;
    const chunks = video.chunks;
    video.chunks = [];
    const mime = video.usedMimeType || video.support.mimeType || 'video/webm';
    const durationMs = Math.max(0, performance.now() - video.startedAt);
    const duration = Math.min(VIDEO_MAX_SECONDS, durationMs / 1000);
    const reason = video.stopReason;
    const error = video.error;
    const stream = video.stream;
    if (video.capTimer) {
      window.clearTimeout(video.capTimer);
      video.capTimer = 0;
    }
    if (video.uiTimer) {
      window.clearInterval(video.uiTimer);
      video.uiTimer = 0;
    }
    video.recording = false;
    video.finishing = false;
    video.recorder = null;
    video.stream = null;
    video.cancelRequested = false;
    if (stream) {
      try {
        stream.getTracks().forEach((track) => track.stop());
      } catch (err) {
        console.debug('[photo booth] stop stream', err);
      }
    }
    hideRecordingIndicator();
    if (cancelled) {
      updateVideoUi();
      return null;
    }
    const blob = chunks.length ? new Blob(chunks, { type: mime }) : null;
    if (!blob || !blob.size) {
      setVideoMessage(`Recording failed${error ? `: ${error}` : ' - no video data'}.`, true);
      updateVideoUi();
      return null;
    }
    const filename = `photo_booth_${Date.now()}.webm`;
    const url = URL.createObjectURL(blob);
    if (video.lastResult?.url) URL.revokeObjectURL(video.lastResult.url);
    const link = document.createElement('a');
    link.download = filename;
    link.href = url;
    link.click();
    const result = {
      blob,
      url,
      filename,
      size: blob.size,
      mimeType: blob.type || mime,
      durationMs,
      durationSeconds: duration,
      reason,
      width: renderer.domElement.width,
      height: renderer.domElement.height,
      chunks: chunks.length,
    };
    video.lastResult = result;
    setVideoMessage(
      `Video saved: ${filename} (${(blob.size / 1024).toFixed(0)} KB, ` +
      `${duration.toFixed(1)} s${reason ? `, ${reason}` : ''})`,
    );
    updateVideoUi();
    ctx.setStatus(`Video saved (${duration.toFixed(1)} s, WebM)`);
    return result;
  }

  function cancelRecording() {
    if (!video.recording && !video.finishing) return;
    video.cancelRequested = true;
    if (video.capTimer) {
      window.clearTimeout(video.capTimer);
      video.capTimer = 0;
    }
    hideRecordingIndicator();
    if (video.recorder && video.recorder.state !== 'inactive') {
      try {
        video.recorder.stop();
      } catch (err) {
        finalizeRecording();
      }
    } else {
      finalizeRecording();
    }
  }

  // ---------------------------------------------------------------------
  // Mode lifecycle

  function enter() {
    if (active) return;
    active = true;
    ctx.clearPose();
    ctx.applyPoseNow();
    stopClipPlayback();
    clip.requestId += 1;
    clip.pendingName = '';
    gesture.name = '';
    resetMoodData();
    cancelRecording();
    video.message = '';
    ensureCatalog();
    updateVideoUi();
    if (video.lastResult) setVideoMessage('Ready for a new recording.');
    framePhotoModel();
    applyBackground();
    renderBackgroundUi();
    updatePoseUi();
    updateMoodAvailability();
    updateMoodUi();
    activateTab(activeTab || 'pose');
  }

  function exit() {
    if (!active) return;
    cancelRecording();
    clip.requestId += 1;
    clip.pendingName = '';
    stopClipPlayback();
    gesture.name = '';
    resetMoodData();
    drag = null;
    viewTween = null;
    active = false;
    hideRecordingIndicator();
    if (video.recording || video.finishing) {
      // The recorder stop event may still be in flight; its callback clears
      // the stream and suppresses the download because cancelRequested is set.
    }
  }

  function beforeModelLoad() {
    cancelRecording();
    clip.requestId += 1;
    clip.pendingName = '';
    stopClipPlayback();
    gesture.name = '';
    resetMoodData();
    frame = null;
    viewTween = null;
    drag = null;
    renderBackgroundUi();
  }

  function afterModelLoad() {
    gesture.name = '';
    clip.name = '';
    clip.pendingName = '';
    resetMoodData();
    updatePoseUi();
    updateMoodAvailability();
    updateMoodUi();
    if (active) {
      framePhotoModel();
      applyBackground();
      renderBackgroundUi();
    }
  }

  function tick(now) {
    if (!active) return;
    stepViewTween(now);
    updateViewReadout();
    updateRecordingIndicator(now);
  }

  function getState() {
    const lastVideo = video.lastResult;
    return {
      active,
      tab: activeTab,
      catalogLoaded: Boolean(catalog),
      catalogError,
      gesture: gesture.name,
      clip: { name: clip.name, pending: clip.pendingName },
      mood: {
        name: mood.name,
        pending: mood.pendingName,
        currentExpressions: { ...mood.currentExpressions },
        targetExpressions: { ...mood.targetExpressions },
        currentBones: JSON.parse(JSON.stringify(mood.currentBones)),
        targetBones: JSON.parse(JSON.stringify(mood.targetBones)),
      },
      view: { ...viewState },
      frame: frame ? {
        center: frame.center.toArray(),
        baseDistance: frame.baseDistance,
      } : null,
      background: {
        mode: bg.mode,
        hasImage: Boolean(bg.image),
        name: bg.name,
        color: currentBackgroundColor(),
      },
      capture: lastCapture ? {
        preset: lastCapture.preset,
        width: lastCapture.width,
        height: lastCapture.height,
        filename: lastCapture.filename,
        usedBackgroundImage: lastCapture.usedBackgroundImage,
        cropped: lastCapture.cropped,
      } : null,
      video: {
        support: { ...video.support },
        recording: video.recording,
        finishing: video.finishing,
        message: video.message,
        last: lastVideo ? {
          filename: lastVideo.filename,
          size: lastVideo.size,
          mimeType: lastVideo.mimeType,
          durationMs: lastVideo.durationMs,
          durationSeconds: lastVideo.durationSeconds,
          reason: lastVideo.reason,
          width: lastVideo.width,
          height: lastVideo.height,
        } : null,
      },
    };
  }

  bindDom();
  renderBackgroundUi();
  updateVideoUi();
  activateTab('pose');

  return {
    isActive: () => active,
    enter,
    exit,
    beforeModelLoad,
    afterModelLoad,
    applyFrameLayers,
    tick,
    applyBackground,
    onTopbarColorChange,
    toggleGesture,
    toggleClip,
    stopPose,
    applyMood,
    setViewPreset,
    resetView,
    capturePhoto,
    startRecording,
    stopRecording,
    cancelRecording,
    detectVideoSupport: () => ({ ...video.support }),
    onResize: () => {
      if (active && frame) applyPhotoView();
    },
    getCatalog: () => catalog,
    getState,
    getLastRecording: () => video.lastResult,
    getLastCapture: () => lastCapture,
  };
}
