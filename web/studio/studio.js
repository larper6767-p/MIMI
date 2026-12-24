// Evelyn Body Studio v0 (Step 17).
// A standalone three.js + three-vrm test bench for the semantic body spec.
// Everything is local: the page is served by src/avatar/studio_server.py and
// imports three/three-vrm from web/vendor.  No CDN, no remote requests.

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { TransformControls } from 'three/addons/controls/TransformControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import {
  validatePose,
  validateTimeline,
  composeBoneDegrees,
  sampleTimeline,
  collisionViolations,
  bodySpecPrompt,
} from './pose_engine.js';

const $ = (id) => document.getElementById(id);
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const clone = (v) => JSON.parse(JSON.stringify(v));
const deg2rad = THREE.MathUtils.degToRad;
const rad2deg = THREE.MathUtils.radToDeg;

const canvas = $('studio-canvas');
const renderer = new THREE.WebGLRenderer({
  canvas,
  antialias: true,
  alpha: false,
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
renderer.outputColorSpace = THREE.SRGBColorSpace;

const scene = new THREE.Scene();
scene.background = new THREE.Color('#1b2030');
const camera = new THREE.PerspectiveCamera(30, 1, 0.01, 100);
camera.position.set(0, 1.05, 3.2);

const hemi = new THREE.HemisphereLight(0xf4f8ff, 0x2b3148, 2.4);
scene.add(hemi);
const key = new THREE.DirectionalLight(0xffffff, 2.2);
key.position.set(1.5, 3, 2.5);
scene.add(key);
const rim = new THREE.DirectionalLight(0x9fc0ff, 1.0);
rim.position.set(-2, 2, -2);
scene.add(rim);
const grid = new THREE.GridHelper(6, 24, 0x3a4564, 0x252d43);
grid.position.y = 0;
scene.add(grid);

const orbit = new OrbitControls(camera, renderer.domElement);
orbit.target.set(0, 1.0, 0);
orbit.enableDamping = true;
orbit.dampingFactor = 0.08;
orbit.screenSpacePanning = true;
orbit.minDistance = 0.3;
orbit.maxDistance = 12;
orbit.update();

const transform = new TransformControls(camera, renderer.domElement);
transform.setMode('rotate');
transform.setSpace('local');
transform.setSize(0.8);
const helper = transform.getHelper();
helper.visible = false;
scene.add(helper);
transform.addEventListener('dragging-changed', (event) => {
  orbit.enabled = !event.value;
});
transform.addEventListener('objectChange', () => {
  state.gizmoMoved = true;
});
transform.addEventListener('mouseUp', onGizmoUp);

const loader = new GLTFLoader();
loader.register((parser) => new VRMLoaderPlugin(parser));

const state = {
  spec: null,
  handLibrary: null,
  specPrompt: '',
  restPoseDeg: {},
  ready: false,
  vrm: null,
  humanoidNames: [],
  expressionNames: [],
  pose: {
    version: 1,
    joints: {},
    hands: { left: 'relaxed', right: 'relaxed' },
    expressions: {},
    gaze: { yaw: 0, pitch: 0 },
  },
  modelPose: null,
  timeline: { version: 1, name: 'Untitled', duration: 4, keys: [] },
  selectedKey: -1,
  selectedBone: '',
  dragBone: '',
  gizmoMoved: false,
  playhead: 0,
  playing: false,
  playStartedAt: 0,
  lastPreviewAt: 0,
  controlInputs: {},
  undo: [],
  redo: [],
  collisions: [],
  lastCollisionAt: 0,
  fpsFrames: 0,
  fpsAt: performance.now(),
  fps: 0,
  applyMs: 0,
};

const spineBones = [
  'hips', 'spine', 'chest', 'upperChest', 'neck', 'head',
  'leftShoulder', 'rightShoulder', 'leftUpperArm', 'rightUpperArm',
  'leftLowerArm', 'rightLowerArm', 'leftHand', 'rightHand',
  'leftThumbMetacarpal', 'leftThumbProximal', 'leftThumbDistal',
  'rightThumbMetacarpal', 'rightThumbProximal', 'rightThumbDistal',
  'leftIndexProximal', 'leftIndexIntermediate', 'leftIndexDistal',
  'rightIndexProximal', 'rightIndexIntermediate', 'rightIndexDistal',
  'leftMiddleProximal', 'leftMiddleIntermediate', 'leftMiddleDistal',
  'rightMiddleProximal', 'rightMiddleIntermediate', 'rightMiddleDistal',
  'leftRingProximal', 'leftRingIntermediate', 'leftRingDistal',
  'rightRingProximal', 'rightRingIntermediate', 'rightRingDistal',
  'leftLittleProximal', 'leftLittleIntermediate', 'leftLittleDistal',
  'rightLittleProximal', 'rightLittleIntermediate', 'rightLittleDistal',
];

function setStatus(text) {
  $('status').textContent = text;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const text = await response.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch (err) {
    data = { error: text };
  }
  if (!response.ok) {
    const message = (data && (data.message || data.error)) || response.statusText;
    throw new Error(message);
  }
  return data;
}

function docKind(document) {
  return document && Array.isArray(document.keys) ? 'timeline' : 'pose';
}

function normalizeDoc(document) {
  if (docKind(document) === 'timeline') {
    return validateTimeline(document, state.spec, {
      handLibrary: state.handLibrary,
    }).timeline;
  }
  return validatePose(document, state.spec, {
    handLibrary: state.handLibrary,
  }).pose;
}

function pushUndo() {
  state.undo.push(clone({ pose: state.pose, timeline: state.timeline }));
  if (state.undo.length > 60) state.undo.shift();
  state.redo.length = 0;
}

function undo() {
  if (!state.undo.length) return;
  state.redo.push(clone({ pose: state.pose, timeline: state.timeline }));
  const previous = state.undo.pop();
  state.pose = previous.pose;
  state.timeline = previous.timeline;
  state.selectedKey = -1;
  state.modelPose = null;
  refreshAllControls();
  renderTimeline();
  setStatus('Undo');
}

function redo() {
  if (!state.redo.length) return;
  state.undo.push(clone({ pose: state.pose, timeline: state.timeline }));
  const next = state.redo.pop();
  state.pose = next.pose;
  state.timeline = next.timeline;
  state.selectedKey = -1;
  state.modelPose = null;
  refreshAllControls();
  renderTimeline();
  setStatus('Redo');
}

async function boot() {
  try {
    const data = await api('/api/body_spec');
    state.spec = data.spec;
    state.handLibrary = data.hand_poses;
    state.specPrompt = data.prompt || bodySpecPrompt(state.spec);
    state.restPoseDeg = data.rest_pose || {};
    state.ready = true;
    buildBoneControls();
    buildHandButtons();
    buildGaze();
    await loadLibrary();
    renderTimeline();
    await loadModelUrl('/characters/MIMI2.vrm', 'MIMI2.vrm');
    setStatus('Ready — drop a .vrm or edit a pose');
  } catch (err) {
    setStatus(`Startup error: ${err.message}`);
    console.error('[studio] startup', err);
  }
}

function buildBoneControls() {
  const host = $('bone-controls');
  host.textContent = '';
  state.controlInputs = {};
  for (const [partName, part] of Object.entries(state.spec.parts || {})) {
    const details = document.createElement('details');
    details.className = 'part';
    details.dataset.part = partName;
    const summary = document.createElement('summary');
    summary.textContent = part.label || partName;
    summary.title = part.description || '';
    summary.addEventListener('click', (event) => {
      event.preventDefault();
      details.open = !details.open;
      const first = (Object.values(part.controls || {})[0] || {}).bones || [];
      if (first.length && first[0].bone) selectBone(first[0].bone);
    });
    details.appendChild(summary);
    for (const [controlName, control] of Object.entries(part.controls || {})) {
      const key = `${partName}.${controlName}`;
      const row = document.createElement('div');
      row.className = 'control';
      const label = document.createElement('label');
      label.textContent = control.label || controlName;
      label.title = control.description || '';
      const range = document.createElement('input');
      range.type = 'range';
      range.min = String(control.min);
      range.max = String(control.max);
      range.step = '0.5';
      range.value = String(state.pose.joints[key] ?? control.default ?? 0);
      const number = document.createElement('input');
      number.type = 'number';
      number.min = String(control.min);
      number.max = String(control.max);
      number.step = '0.5';
      number.value = range.value;
      range.addEventListener('pointerdown', pushUndo);
      range.addEventListener('keydown', pushUndo, { once: false });
      number.addEventListener('focus', pushUndo);
      const apply = (raw) => {
        const value = clamp(Number(raw) || 0, Number(control.min), Number(control.max));
        setJoint(key, value);
        range.value = String(value);
        number.value = String(value);
      };
      range.addEventListener('input', () => apply(range.value));
      number.addEventListener('change', () => apply(number.value));
      row.append(label, range, number);
      details.appendChild(row);
      state.controlInputs[key] = { range, number, control, partName, controlName };
    }
    host.appendChild(details);
  }
}

function buildHandButtons() {
  for (const side of ['left', 'right']) {
    const host = $(`${side}-hand-poses`);
    host.textContent = '';
    for (const poseName of state.spec.hands?.poses || []) {
      const button = document.createElement('button');
      button.textContent = poseName;
      button.dataset.pose = poseName;
      button.addEventListener('click', () => {
        pushUndo();
        setHand(side, poseName);
      });
      host.appendChild(button);
    }
  }
  refreshHandButtons();
}

function buildGaze() {
  $('gaze-yaw').addEventListener('input', () => {
    state.pose.gaze = state.pose.gaze || {};
    state.pose.gaze.yaw = Number($('gaze-yaw').value);
    state.modelPose = null;
  });
  $('gaze-pitch').addEventListener('input', () => {
    state.pose.gaze = state.pose.gaze || {};
    state.pose.gaze.pitch = Number($('gaze-pitch').value);
    state.modelPose = null;
  });
}

function buildExpressionControls() {
  const host = $('expression-controls');
  host.textContent = '';
  const names = state.expressionNames;
  if (!names.length) {
    const note = document.createElement('p');
    note.className = 'hint';
    note.textContent = 'This model reports no expressions.';
    host.appendChild(note);
    return;
  }
  for (const name of names) {
    const row = document.createElement('div');
    row.className = 'control';
    const label = document.createElement('label');
    label.textContent = name;
    const range = document.createElement('input');
    range.type = 'range';
    range.min = '0';
    range.max = '1';
    range.step = '0.01';
    range.value = String(state.pose.expressions?.[name] || 0);
    range.addEventListener('input', () => {
      state.pose.expressions = state.pose.expressions || {};
      state.pose.expressions[name] = Number(range.value);
      state.modelPose = null;
    });
    range.addEventListener('pointerdown', pushUndo);
    row.append(label, range);
    host.appendChild(row);
  }
}

function refreshHandButtons() {
  for (const side of ['left', 'right']) {
    const current = state.pose.hands?.[side];
    for (const button of document.querySelectorAll(`#${side}-hand-poses button`)) {
      const active = typeof current === 'string' && button.dataset.pose === current;
      button.classList.toggle('active', active);
    }
  }
}

function refreshAllControls() {
  for (const [key, entry] of Object.entries(state.controlInputs)) {
    const value = state.pose.joints?.[key] ?? entry.control.default ?? 0;
    entry.range.value = String(value);
    entry.number.value = String(value);
  }
  refreshHandButtons();
  const yaw = state.pose.gaze?.yaw ?? 0;
  const pitch = state.pose.gaze?.pitch ?? 0;
  $('gaze-yaw').value = String(yaw);
  $('gaze-pitch').value = String(pitch);
  for (const input of document.querySelectorAll('#expression-controls input[type="range"]')) {
    const label = input.previousElementSibling;
    input.value = String(state.pose.expressions?.[label.textContent] || 0);
  }
  $('tl-name').value = state.timeline.name || 'Untitled';
}

function mirrorKey(key) {
  if (key.startsWith('left')) return `right${key.slice(4)}`;
  if (key.startsWith('right')) return `left${key.slice(5)}`;
  return '';
}

function setJoint(key, value) {
  state.pose.joints = state.pose.joints || {};
  state.pose.joints[key] = Number(value);
  if ($('mirror').checked) {
    const other = mirrorKey(key);
    if (other && state.controlInputs[other]) {
      state.pose.joints[other] = Number(value);
    }
  }
  state.modelPose = null;
}

function setHand(side, name) {
  state.pose.hands = state.pose.hands || {};
  state.pose.hands[side] = name;
  if ($('mirror').checked) {
    state.pose.hands[side === 'left' ? 'right' : 'left'] = name;
  }
  refreshHandButtons();
  state.modelPose = null;
}

function selectBone(boneName) {
  state.selectedBone = boneName;
  $('selected-bone').innerHTML = boneName
    ? `<strong>${boneName}</strong>`
    : 'None';
  for (const part of document.querySelectorAll('.part')) {
    const controls = state.spec?.parts?.[part.dataset.part]?.controls || {};
    const match = Object.values(controls).some((control) =>
      (control.bones || []).some((mapping) => mapping.bone === boneName),
    );
    part.classList.toggle('selected', Boolean(match));
  }
  if (!state.vrm || !boneName) {
    transform.detach();
    helper.visible = false;
    return;
  }
  const node = state.vrm.humanoid.getNormalizedBoneNode(boneName);
  if (!node) {
    setStatus(`Bone ${boneName} is not on this model`);
    transform.detach();
    helper.visible = false;
    return;
  }
  helper.visible = true;
  transform.attach(node);
  state.dragBone = '';
}

function mappingValue(control, mapping, boneName, axis) {
  const node = state.vrm.humanoid.getNormalizedBoneNode(boneName);
  if (!node) return 0;
  const rest = state.restPoseDeg[boneName]?.[axis] || 0;
  const delta = rad2deg(node.rotation[axis]) - rest;
  return delta / ((mapping.sign ?? 1) * (mapping.weight ?? 1));
}

function onGizmoUp() {
  const boneName = state.selectedBone;
  const node = state.vrm?.humanoid.getNormalizedBoneNode(boneName);
  if (!node || !state.spec) return;
  const rest = state.restPoseDeg[boneName] || {};
  let axis = 'x';
  let best = 0;
  for (const candidate of ['x', 'y', 'z']) {
    const delta = Math.abs(rad2deg(node.rotation[candidate]) - (rest[candidate] || 0));
    if (delta > best) {
      best = delta;
      axis = candidate;
    }
  }
  if (best < 0.01) {
    state.dragBone = '';
    return;
  }
  const candidates = [];
  for (const [partName, part] of Object.entries(state.spec.parts || {})) {
    for (const [controlName, control] of Object.entries(part.controls || {})) {
      for (const mapping of control.bones || []) {
        if (mapping.bone !== boneName || mapping.axis !== axis) continue;
        candidates.push({
          key: `${partName}.${controlName}`,
          control,
          mapping,
          weight: mapping.weight ?? 1,
        });
      }
    }
  }
  if (!candidates.length) {
    setStatus(`${boneName}.${axis} is not exposed by the Body Spec`);
    state.dragBone = '';
    return;
  }
  candidates.sort((a, b) => b.weight - a.weight);
  const chosen = candidates[0];
  let value = mappingValue(chosen.control, chosen.mapping, boneName, axis);
  value = clamp(value, Number(chosen.control.min), Number(chosen.control.max));
  pushUndo();
  setJoint(chosen.key, Math.round(value * 2) / 2);
  refreshAllControls();
  state.dragBone = '';
  state.modelPose = null;
  setStatus(`${chosen.key} = ${value.toFixed(1)}°`);
}

function onModelClick(event) {
  if (!state.vrm || transform.dragging || transform.axis || state.gizmoMoved) return;
  const rect = renderer.domElement.getBoundingClientRect();
  if (
    event.clientX < rect.left || event.clientX > rect.right ||
    event.clientY < rect.top || event.clientY > rect.bottom
  ) return;
  const ndc = new THREE.Vector2(
    ((event.clientX - rect.left) / rect.width) * 2 - 1,
    -((event.clientY - rect.top) / rect.height) * 2 + 1,
  );
  const raycaster = new THREE.Raycaster();
  raycaster.setFromCamera(ndc, camera);
  const hits = raycaster.intersectObject(state.vrm.scene, true);
  if (!hits.length) return;
  const point = hits[0].point;
  let bestName = '';
  let bestDistance = Infinity;
  const v = new THREE.Vector3();
  for (const name of state.humanoidNames) {
    const node = state.vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) continue;
    node.getWorldPosition(v);
    const distance = v.distanceTo(point);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestName = name;
    }
  }
  if (bestName) {
    selectBone(bestName);
    setStatus(`Selected ${bestName} (${(bestDistance * 1000).toFixed(0)} mm from click)`);
  }
}

function applyModelPose() {
  if (!state.vrm || !state.spec) return;
  const started = performance.now();
  const source = state.modelPose || state.pose;
  const clean = validatePose(source, state.spec, {
    handLibrary: state.handLibrary,
    expressions: state.expressionNames,
  }).pose;
  const composed = composeBoneDegrees(
    clean,
    state.restPoseDeg,
    state.spec,
    { handLibrary: state.handLibrary },
  );
  for (const name of state.humanoidNames) {
    if (name === state.dragBone) continue;
    const node = state.vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) continue;
    const axes = composed[name] || { x: 0, y: 0, z: 0 };
    node.rotation.order = 'XYZ';
    node.rotation.set(
      deg2rad(Number(axes.x || 0)),
      deg2rad(Number(axes.y || 0)),
      deg2rad(Number(axes.z || 0)),
    );
  }
  if (state.vrm.lookAt) {
    state.vrm.lookAt.yaw = deg2rad(30 * (clean.gaze?.yaw || 0));
    state.vrm.lookAt.pitch = deg2rad(30 * (clean.gaze?.pitch || 0));
  }
  const manager = state.vrm.expressionManager;
  if (manager) {
    for (const name of state.expressionNames) {
      manager.setValue(name, 0);
    }
    for (const [name, weight] of Object.entries(clean.expressions || {})) {
      manager.setValue(name, weight);
    }
  }
  state.applyMs = performance.now() - started;
}

function checkCollisions(now) {
  if (!state.vrm || now - state.lastCollisionAt < 250) return;
  state.lastCollisionAt = now;
  const v = new THREE.Vector3();
  const positions = {};
  for (const name of state.humanoidNames) {
    const node = state.vrm.humanoid.getNormalizedBoneNode(name);
    if (!node) continue;
    node.getWorldPosition(v);
    positions[name] = [v.x, v.y, v.z];
  }
  state.collisions = collisionViolations(positions, state.spec);
  const badge = $('collision-badge');
  badge.classList.remove('hidden', 'warn', 'ok');
  if (state.collisions.length) {
    const first = state.collisions[0];
    badge.classList.add('warn');
    badge.textContent =
      `Collision guard: ${first.a} vs ${first.b} ` +
      `${(first.distance * 1000).toFixed(0)} mm < ${(first.threshold * 1000).toFixed(0)} mm`;
  } else {
    badge.classList.add('ok');
    badge.textContent = 'Collision guard: clear';
  }
}

function frameModel() {
  if (!state.vrm) return;
  const box = new THREE.Box3().setFromObject(state.vrm.scene);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const distance = Math.max(size.y / (2 * Math.tan(deg2rad(camera.fov / 2))), 0.8) * 1.12;
  orbit.target.set(center.x, center.y * 0.98, center.z);
  camera.position.set(center.x, center.y, center.z + distance);
  camera.near = 0.01;
  camera.far = Math.max(20, distance * 10);
  camera.updateProjectionMatrix();
  orbit.update();
}

function disposeCurrentModel() {
  transform.detach();
  helper.visible = false;
  if (!state.vrm) return;
  scene.remove(state.vrm.scene);
  try {
    VRMUtils.deepDispose(state.vrm.scene);
  } catch (err) {
    console.warn('[studio] dispose', err);
  }
  state.vrm = null;
  state.humanoidNames = [];
  state.expressionNames = [];
}

function loadModelUrl(url, label, attempt = 0) {
  return new Promise((resolve, reject) => {
    disposeCurrentModel();
    setStatus(`Loading ${label}…`);
    loader.load(
      url,
      (gltf) => {
        const vrm = gltf.userData.vrm;
        if (!vrm) {
          setStatus(`${label} is not a VRM`);
          reject(new Error('not a VRM'));
          return;
        }
        state.vrm = vrm;
        if (vrm.meta?.metaVersion === '0') VRMUtils.rotateVRM0(vrm);
        try {
          VRMUtils.removeUnnecessaryVertices(vrm.scene);
        } catch (err) {
          console.debug('[studio] vertex cleanup', err);
        }
        vrm.scene.traverse((object) => {
          object.frustumCulled = false;
        });
        scene.add(vrm.scene);
        const humanBones = vrm.humanoid?.humanBones;
        state.humanoidNames = humanBones
          ? Object.keys(humanBones)
          : [...spineBones];
        const expressions = vrm.expressionManager?.expressions || [];
        state.expressionNames = [...new Set(
          expressions.map((expression) => expression.expressionName),
        )].sort();
        $('drop-hint').classList.add('hidden');
        state.pose = {
          version: 1,
          joints: {},
          hands: {
            left: state.spec.hands?.poses?.[0] || 'relaxed',
            right: state.spec.hands?.poses?.[0] || 'relaxed',
          },
          expressions: {},
          gaze: { yaw: 0, pitch: 0 },
        };
        state.modelPose = null;
        buildExpressionControls();
        refreshAllControls();
        if (!state.timeline.keys.length) {
          state.timeline.keys = [{
            t: 0,
            ease: 'smooth',
            pose: clone(state.pose),
          }];
          state.selectedKey = 0;
          state.timeline.duration = Math.max(Number(state.timeline.duration) || 4, 1);
          renderTimeline();
        }
        applyModelPose();
        vrm.update(0);
        frameModel();
        setStatus(`${label} loaded — ${state.expressionNames.length} expressions`);
        resolve(vrm);
      },
      (progress) => {
        if (progress.total) {
          setStatus(`Loading ${label}… ${Math.round(100 * progress.loaded / progress.total)}%`);
        }
      },
      (error) => {
        // A transient 404 during startup can happen if the server is still
        // warming; retry once before surfacing the error.
        if (attempt < 1) {
          window.setTimeout(() => {
            loadModelUrl(url, label, attempt + 1).then(resolve).catch(reject);
          }, 200);
          return;
        }
        const message = error?.message || String(error);
        setStatus(`Could not load ${label}: ${message}`);
        console.error('[studio] load', message);
        reject(error);
      },
    );
  });
}

async function uploadVrm(file) {
  if (!file) return;
  setStatus(`Validating ${file.name}…`);
  try {
    const response = await fetch('/api/validate', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'X-Filename': file.name,
      },
      body: file,
    });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      throw new Error(data.message || data.error || 'validation failed');
    }
    await loadModelUrl(data.url, data.filename);
  } catch (err) {
    setStatus(`Model rejected: ${err.message}`);
    console.warn('[studio] upload', err);
  }
}

async function loadLibrary() {
  const host = $('pose-library');
  host.textContent = '';
  try {
    const data = await api('/api/poses');
    for (const entry of data.poses || []) {
      const row = document.createElement('div');
      row.className = 'library-item';
      const text = document.createElement('div');
      const title = document.createElement('strong');
      title.textContent = entry.name;
      const detail = document.createElement('small');
      detail.textContent = entry.description || entry.kind;
      text.append(title, detail);
      const load = document.createElement('button');
      load.textContent = 'Load';
      load.addEventListener('click', () => loadLibraryEntry(entry.filename, false));
      const play = document.createElement('button');
      play.textContent = 'Play';
      play.addEventListener('click', () => loadLibraryEntry(entry.filename, true));
      const actions = document.createElement('div');
      actions.className = 'row-actions';
      actions.append(load, play);
      row.append(text, actions);
      host.appendChild(row);
    }
    if (!(data.poses || []).length) {
      host.textContent = 'No poses in assets/poses yet.';
    }
  } catch (err) {
    host.textContent = `Could not load library: ${err.message}`;
  }
}

async function loadLibraryEntry(filename, play) {
  try {
    const data = await api(`/api/poses/${encodeURIComponent(filename)}`);
    const document = data.document;
    pushUndo();
    if (docKind(document) === 'timeline') {
      state.timeline = normalizeDoc(document);
      state.timeline.name = document.name || state.timeline.name;
      state.timeline.duration = Math.max(
        Number(state.timeline.duration || 0),
        state.timeline.keys[state.timeline.keys.length - 1]?.t || 0,
        0.1,
      );
      state.selectedKey = 0;
      setPlayhead(0);
      previewAt(0);
      if (play) startPlayback();
      setStatus(`Loaded timeline ${state.timeline.name}`);
    } else {
      state.pose = normalizeDoc(document);
      state.modelPose = null;
      state.timeline = {
        version: 1,
        name: `${document.name || filename} (pose)`,
        duration: 4,
        keys: [{ t: 0, ease: 'smooth', pose: clone(state.pose) }],
      };
      state.selectedKey = 0;
      setPlayhead(0);
      refreshAllControls();
      setStatus(`Loaded pose ${document.name || filename}`);
    }
    renderTimeline();
    $('tl-duration').value = String(state.timeline.duration);
    $('tl-scrub').max = String(state.timeline.duration);
  } catch (err) {
    setStatus(`Could not load ${filename}: ${err.message}`);
  }
}

function previewAt(t) {
  const sampled = sampleTimeline(state.timeline, t, state.spec, {
    handLibrary: state.handLibrary,
  });
  state.pose = sampled;
  state.modelPose = sampled;
  refreshAllControls();
}

function currentPoseDocument() {
  const clean = validatePose(state.pose, state.spec, {
    handLibrary: state.handLibrary,
    expressions: state.expressionNames,
  }).pose;
  clean.name = $('save-name').value.trim() || 'studio_pose';
  clean.description = 'Authored in the Step 17 Web Studio.';
  clean.when_to_use = 'Demonstration pose from the Studio.';
  clean.tags = ['studio'];
  return clean;
}

function currentTimelineDocument() {
  const keys = state.timeline.keys.map((key) => clone(key));
  const duration = Math.max(0.1, Number(state.timeline.duration) || 0.1);
  const last = keys[keys.length - 1];
  if (keys.length && last && last.t < duration) {
    keys.push({
      t: duration,
      ease: 'smooth',
      pose: clone(last.pose),
    });
  }
  const timeline = normalizeDoc({
    version: 1,
    name: $('tl-name').value.trim() || 'Untitled',
    duration,
    keys,
  });
  timeline.name = $('tl-name').value.trim() || 'Untitled';
  timeline.description = 'Timeline authored in the Step 17 Web Studio.';
  timeline.when_to_use = 'Demonstration timeline from the Studio.';
  timeline.tags = ['studio'];
  return timeline;
}

async function saveDocument(kind) {
  try {
    pushUndo();
    const filename = $('save-name').value.trim() || 'studio_pose';
    const document = kind === 'timeline'
      ? currentTimelineDocument()
      : currentPoseDocument();
    const result = await api('/api/poses', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename, document }),
    });
    setStatus(`Saved assets/poses/${result.filename} (${result.kind})`);
    await loadLibrary();
  } catch (err) {
    setStatus(`Save failed: ${err.message}`);
  }
}

function renderTimeline() {
  const track = $('tl-track');
  track.textContent = '';
  const duration = Math.max(Number(state.timeline.duration) || 4, 0.1);
  state.timeline.keys.forEach((key, index) => {
    const marker = document.createElement('button');
    marker.className = 'tl-key';
    marker.style.left = `${clamp((key.t / duration) * 100, 0, 100)}%`;
    marker.title = `t=${key.t.toFixed(2)}s ${key.ease}`;
    marker.addEventListener('click', (event) => {
      event.stopPropagation();
      state.selectedKey = index;
      setPlayhead(key.t);
      previewAt(key.t);
      renderTimeline();
    });
    marker.addEventListener('pointerdown', (event) => {
      event.stopPropagation();
      pushUndo();
      state.selectedKey = index;
      renderTimeline();
      const rect = track.getBoundingClientRect();
      const move = (moveEvent) => {
        const t = clamp(
          ((moveEvent.clientX - rect.left) / rect.width) * duration,
          0,
          duration,
        );
        state.timeline.keys[index].t = Math.round(t * 100) / 100;
        marker.style.left = `${(t / duration) * 100}%`;
        setPlayhead(t);
      };
      const up = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        state.timeline.keys.sort((a, b) => a.t - b.t);
        renderTimeline();
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
    });
    track.appendChild(marker);
    const label = document.createElement('span');
    label.className = 'tl-key-label';
    label.style.left = `${clamp((key.t / duration) * 100, 0, 100)}%`;
    label.textContent = `${key.t.toFixed(1)}s`;
    track.appendChild(label);
  });
  $('tl-scrub').max = String(duration);
  $('tl-duration').value = String(duration);
  const selected = state.timeline.keys[state.selectedKey];
  if (selected) $('tl-ease').value = selected.ease || 'smooth';
}

function setPlayhead(t) {
  state.playhead = Math.max(0, Number(t) || 0);
  $('tl-scrub').value = String(state.playhead);
}

function addKeyframe() {
  pushUndo();
  const pose = validatePose(state.pose, state.spec, {
    handLibrary: state.handLibrary,
  }).pose;
  const key = {
    t: Math.round(state.playhead * 100) / 100,
    ease: $('tl-ease').value || 'smooth',
    pose,
  };
  state.timeline.keys.push(key);
  state.timeline.keys.sort((a, b) => a.t - b.t);
  state.selectedKey = state.timeline.keys.indexOf(key);
  const duration = Math.max(Number(state.timeline.duration) || 4, key.t, 0.1);
  state.timeline.duration = duration;
  renderTimeline();
  setStatus(`Keyframe at ${key.t.toFixed(2)}s`);
}

function deleteKeyframe() {
  if (state.selectedKey < 0 || !state.timeline.keys[state.selectedKey]) return;
  pushUndo();
  state.timeline.keys.splice(state.selectedKey, 1);
  state.selectedKey = Math.min(state.selectedKey, state.timeline.keys.length - 1);
  renderTimeline();
  setStatus('Keyframe deleted');
}

function startPlayback() {
  if (!state.timeline.keys.length) return;
  if (state.playhead >= state.timeline.duration) setPlayhead(0);
  state.playing = true;
  state.playStartedAt = performance.now() - state.playhead * 1000;
  $('tl-play').textContent = 'Pause';
}

function stopPlayback() {
  state.playing = false;
  $('tl-play').textContent = 'Play';
}

function stepPlayback(now) {
  if (!state.playing) return;
  const duration = Math.max(Number(state.timeline.duration) || 0.1, 0.1);
  let t = (now - state.playStartedAt) / 1000;
  if (t > duration) {
    t %= duration;
    state.playStartedAt = now - t * 1000;
  }
  setPlayhead(t);
  if (now - state.lastPreviewAt > 33) {
    state.lastPreviewAt = now;
    previewAt(t);
  }
}

function exportSpec() {
  const text = state.specPrompt || bodySpecPrompt(state.spec);
  $('spec-text').textContent = text;
  $('spec-modal').classList.remove('hidden');
}

function captureDataURL() {
  renderer.render(scene, camera);
  return renderer.domElement.toDataURL('image/png');
}

function screenshot() {
  const link = document.createElement('a');
  link.download = `studio_${Date.now()}.png`;
  link.href = captureDataURL();
  link.click();
  setStatus('Screenshot saved');
}

function bindUi() {
  $('load-mimi').addEventListener('click', () => {
    loadModelUrl('/characters/MIMI2.vrm', 'MIMI2.vrm').catch(() => {});
  });
  $('vrm-file').addEventListener('change', (event) => {
    uploadVrm(event.target.files?.[0]);
    event.target.value = '';
  });
  $('json-file').addEventListener('change', async (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    try {
      const document = JSON.parse(await file.text());
      pushUndo();
      if (docKind(document) === 'timeline') {
        state.timeline = normalizeDoc(document);
        state.selectedKey = 0;
        setPlayhead(0);
        previewAt(0);
        renderTimeline();
      } else {
        state.pose = normalizeDoc(document);
        state.modelPose = null;
        refreshAllControls();
      }
      setStatus(`Loaded ${file.name}`);
    } catch (err) {
      setStatus(`Could not load JSON: ${err.message}`);
    }
  });
  const viewport = $('viewport');
  viewport.addEventListener('dragover', (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
  });
  viewport.addEventListener('drop', (event) => {
    event.preventDefault();
    const file = [...(event.dataTransfer.files || [])].find((item) =>
      item.name.toLowerCase().endsWith('.vrm'),
    );
    if (file) uploadVrm(file);
  });
  $('undo').addEventListener('click', undo);
  $('redo').addEventListener('click', redo);
  $('export-spec').addEventListener('click', exportSpec);
  $('copy-spec').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('spec-text').textContent);
      setStatus('Body Spec copied');
    } catch (err) {
      setStatus('Clipboard blocked; select the text manually');
    }
  });
  $('close-spec').addEventListener('click', () => $('spec-modal').classList.add('hidden'));
  $('screenshot').addEventListener('click', screenshot);
  $('bg-color').addEventListener('input', () => {
    scene.background = new THREE.Color($('bg-color').value);
  });
  $('gizmo-mode').addEventListener('click', () => {
    transform.setMode(transform.mode === 'rotate' ? 'translate' : 'rotate');
    $('gizmo-mode').textContent = transform.mode === 'rotate' ? 'Rotate' : 'Translate';
  });
  $('detach').addEventListener('click', () => selectBone(''));
  $('tl-play').addEventListener('click', () => {
    if (state.playing) stopPlayback();
    else startPlayback();
  });
  $('tl-add').addEventListener('click', addKeyframe);
  $('tl-delete').addEventListener('click', deleteKeyframe);
  $('tl-duration').addEventListener('change', () => {
    state.timeline.duration = Math.max(0.1, Number($('tl-duration').value) || 4);
    renderTimeline();
  });
  $('tl-ease').addEventListener('change', () => {
    const key = state.timeline.keys[state.selectedKey];
    if (key) key.ease = $('tl-ease').value;
  });
  $('tl-name').addEventListener('input', () => {
    state.timeline.name = $('tl-name').value;
  });
  $('tl-scrub').addEventListener('input', () => {
    stopPlayback();
    setPlayhead(Number($('tl-scrub').value));
    previewAt(state.playhead);
  });
  $('save-timeline').addEventListener('click', () => saveDocument('timeline'));
  $('save-pose').addEventListener('click', () => saveDocument('pose'));
  renderer.domElement.addEventListener('pointerup', onModelClick);
  window.addEventListener('keydown', (event) => {
    const tag = event.target?.tagName;
    const editing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
    if (event.ctrlKey && event.key.toLowerCase() === 'z') {
      event.preventDefault();
      if (event.shiftKey) redo();
      else undo();
    } else if (event.code === 'Space' && !editing) {
      event.preventDefault();
      if (state.playing) stopPlayback();
      else startPlayback();
    }
  });
}

function resize() {
  const width = canvas.clientWidth || 1;
  const height = canvas.clientHeight || 1;
  renderer.setSize(width, height, false);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);

let lastFrameAt = performance.now();
function animate(now) {
  requestAnimationFrame(animate);
  const dt = Math.min((now - lastFrameAt) / 1000, 0.1);
  lastFrameAt = now;
  stepPlayback(now);
  if (state.vrm) {
    applyModelPose();
    state.vrm.update(dt);
  }
  orbit.update();
  renderer.render(scene, camera);
  checkCollisions(now);
  state.fpsFrames += 1;
  if (now - state.fpsAt >= 1000) {
    state.fps = (state.fpsFrames * 1000) / (now - state.fpsAt);
    state.fpsFrames = 0;
    state.fpsAt = now;
    $('perf-badge').textContent =
      `${state.fps.toFixed(0)} fps · apply ${state.applyMs.toFixed(2)} ms`;
    window.studioPerf = {
      fps: state.fps,
      applyMs: state.applyMs,
      playing: state.playing,
      collisions: state.collisions.length,
    };
  }
}

// The gizmo needs the selected normalized bone excluded from the per-frame
// pose write while the user drags it; release it on pointer down.
renderer.domElement.addEventListener('pointerdown', () => {
  state.gizmoMoved = false;
  if (state.selectedBone && transform.axis) state.dragBone = state.selectedBone;
});
window.addEventListener('pointerup', () => {
  if (!transform.dragging) state.dragBone = '';
});

window.studio = {
  applyPose(document) {
    pushUndo();
    state.pose = normalizeDoc(document);
    state.modelPose = null;
    refreshAllControls();
    applyModelPose();
    return state.pose;
  },
  applyTimeline(document) {
    pushUndo();
    state.timeline = normalizeDoc(document);
    state.timeline.duration = Math.max(
      state.timeline.duration,
      state.timeline.keys[state.timeline.keys.length - 1]?.t || 0,
      0.1,
    );
    state.selectedKey = 0;
    setPlayhead(0);
    previewAt(0);
    renderTimeline();
    return state.timeline;
  },
  setPlayhead(t) {
    setPlayhead(t);
    previewAt(state.playhead);
  },
  play: startPlayback,
  pause: stopPlayback,
  selectBone,
  getPose: () => clone(state.pose),
  getTimeline: () => clone(state.timeline),
  getState: () => ({
    ready: state.ready,
    model: Boolean(state.vrm),
    expressions: [...state.expressionNames],
    collisions: clone(state.collisions),
    fps: state.fps,
    applyMs: state.applyMs,
  }),
  save: saveDocument,
  screenshot,
  captureDataURL,
};

bindUi();
resize();
boot().catch((err) => {
  setStatus(`Startup failed: ${err.message}`);
  console.error('[studio] boot', err);
});
requestAnimationFrame(animate);
