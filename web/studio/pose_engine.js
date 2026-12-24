// Semantic body spec + pose engine (Step 17), browser twin of
// src/avatar/body_spec.py.  Pure: no three.js import, no DOM.  The Studio and
// the Node parity test both load config/body_spec.json and
// config/vrm_hand_poses.json and call these functions.
//
// The numeric contract: validatePose() clamps, poseToBoneDegrees() expands a
// pose to offsets relative to the rest pose in degrees, sampleTimeline()
// interpolates, limitPoseSpeed() rate-limits one step.  Keep this file in lock
// step with body_spec.py: tests/test_pose_parity.py compares both on MIMI2.

export const BODY_SPEC_VERSION = 1;
export const FINGER_NAMES = ['Thumb', 'Index', 'Middle', 'Ring', 'Little'];
export const EASE_NAMES = ['linear', 'smooth', 'ease_in', 'ease_out', 'step'];

const SIDES = ['left', 'right'];
const HAND_CHAINS = {
  Thumb: [
    ['ThumbMetacarpal', 'Metacarpal'],
    ['ThumbProximal', 'Proximal'],
    ['ThumbDistal', 'Distal'],
  ],
  Index: [
    ['Proximal', 'Proximal'],
    ['Intermediate', 'Intermediate'],
    ['Distal', 'Distal'],
  ],
  Middle: [
    ['Proximal', 'Proximal'],
    ['Intermediate', 'Intermediate'],
    ['Distal', 'Distal'],
  ],
  Ring: [
    ['Proximal', 'Proximal'],
    ['Intermediate', 'Intermediate'],
    ['Distal', 'Distal'],
  ],
  Little: [
    ['Proximal', 'Proximal'],
    ['Intermediate', 'Intermediate'],
    ['Distal', 'Distal'],
  ],
};

export class BodySpecError extends Error {}

const isNumber = (value) =>
  typeof value === 'number' && Number.isFinite(value);
const clamp = (value, lo, hi) => (value < lo ? lo : value > hi ? hi : value);

export function validateBodySpec(spec) {
  if (!spec || typeof spec !== 'object' || Array.isArray(spec)) {
    throw new BodySpecError('Body spec must be a JSON object');
  }
  if (Number(spec.version || 0) !== BODY_SPEC_VERSION) {
    throw new BodySpecError(`Unsupported body spec version ${spec.version}`);
  }
  const parts = spec.parts;
  if (!parts || typeof parts !== 'object') {
    throw new BodySpecError("Body spec needs a non-empty 'parts' object");
  }
  const names = Object.keys(parts);
  if (!names.length) {
    throw new BodySpecError("Body spec needs a non-empty 'parts' object");
  }
  for (const partName of names) {
    const part = parts[partName];
    if (!part || typeof part !== 'object') {
      throw new BodySpecError(`Part '${partName}' must be an object`);
    }
    const controls = part.controls;
    if (!controls || typeof controls !== 'object') {
      throw new BodySpecError(`Part '${partName}' needs controls`);
    }
    if (!Object.keys(controls).length) {
      throw new BodySpecError(`Part '${partName}' needs controls`);
    }
    for (const controlName of Object.keys(controls)) {
      const control = controls[controlName];
      if (!control || typeof control !== 'object') {
        throw new BodySpecError(`Control ${partName}.${controlName} must be an object`);
      }
      for (const key of ['min', 'max']) {
        if (!isNumber(control[key])) {
          throw new BodySpecError(`Control ${partName}.${controlName} needs numeric ${key}`);
        }
      }
      if (Number(control.min) > Number(control.max)) {
        throw new BodySpecError(`Control ${partName}.${controlName} has min > max`);
      }
      if (control.bones !== undefined && !Array.isArray(control.bones)) {
        throw new BodySpecError(`Control ${partName}.${controlName} bones must be a list`);
      }
    }
  }
  return spec;
}

export function iterControls(spec) {
  const out = [];
  for (const [partName, part] of Object.entries(spec.parts || {})) {
    for (const [controlName, control] of Object.entries(part.controls || {})) {
      out.push([partName, controlName, control]);
    }
  }
  return out;
}

const controlTable = (spec) => {
  const table = {};
  for (const [part, control, cfg] of iterControls(spec)) {
    table[`${part}.${control}`] = cfg;
  }
  return table;
};

const defaultJoint = (control) =>
  isNumber(control.default) ? Number(control.default) : 0;

export function bodySpecPrompt(spec) {
  const lines = [
    'BODY SPEC v1 - degrees relative to the rest pose; +yaw turns to her left, ' +
      '+pitch lifts the chin, +roll tilts toward her left shoulder.',
  ];
  for (const [partName, part] of Object.entries(spec.parts || {})) {
    const clauses = [];
    for (const [controlName, control] of Object.entries(part.controls || {})) {
      const lo = Number(control.min ?? 0);
      const hi = Number(control.max ?? 0);
      const description = String(control.description || '').trim().replace(/\.$/, '');
      clauses.push(
        `${controlName} ${fmt(lo)}..${fmt(hi)} (${description})`,
      );
    }
    lines.push(`- ${partName}: ${clauses.join('; ')}`);
  }
  const hands = spec.hands || {};
  lines.push(
    `- hands: ${(hands.poses || []).join('|')} or per-finger curl 0..1 ` +
      '(Thumb/Index/Middle/Ring/Little).',
  );
  const gazeParts = [];
  for (const [name, cfg] of Object.entries((spec.gaze || {}).controls || {})) {
    gazeParts.push(`${name} ${fmt(cfg.min ?? -1)}..${fmt(cfg.max ?? 1)}`);
  }
  lines.push(`- gaze: ${gazeParts.join(', ')} (normalized look).`);
  lines.push('- expressions: model-provided VRM expression weights 0..1.');
  return lines.join('\n');
}

const fmt = (value) => {
  if (Number.isInteger(value)) return String(value);
  return String(Number(value.toFixed(6)));
};

export function handCurls(value, handLibrary) {
  if (typeof value === 'string') {
    const pose = (handLibrary.poses || {})[value];
    if (!pose) return null;
    const out = {};
    for (const finger of FINGER_NAMES) out[finger] = Number(pose[finger] || 0);
    return out;
  }
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const out = {};
    for (const finger of FINGER_NAMES) {
      const raw = value[finger] ?? 0;
      if (!isNumber(raw)) return null;
      out[finger] = clamp(Number(raw), 0, 1);
    }
    return out;
  }
  return null;
}

function cleanHands(value, handLibrary, warnings) {
  if (value === undefined || value === null) return {};
  if (typeof value !== 'object' || Array.isArray(value)) {
    warnings.push('hands: must be an object; ignored');
    return {};
  }
  const out = {};
  for (const side of SIDES) {
    if (!(side in value)) continue;
    const curls = handCurls(value[side], handLibrary);
    if (curls === null) {
      warnings.push(`hands.${side}: unknown pose or curl; ignored`);
      continue;
    }
    out[side] = curls;
  }
  for (const key of Object.keys(value)) {
    if (!SIDES.includes(key)) warnings.push(`hands.${key}: unknown side; ignored`);
  }
  return out;
}

export function validatePose(pose, spec, options = {}) {
  const expressionsAllowed = options.expressions
    ? new Set([...options.expressions].map(String))
    : null;
  const handLibrary = options.handLibrary;
  const warnings = [];
  if (!pose || typeof pose !== 'object' || Array.isArray(pose)) {
    warnings.push('pose: must be an object; using empty pose');
    pose = {};
  }
  let version = Number(pose.version ?? BODY_SPEC_VERSION) || BODY_SPEC_VERSION;
  if (version !== BODY_SPEC_VERSION) {
    warnings.push(`pose.version ${version}: expected ${BODY_SPEC_VERSION}; coerced`);
    version = BODY_SPEC_VERSION;
  }
  const table = controlTable(spec);
  let jointsIn = pose.joints || {};
  if (!jointsIn || typeof jointsIn !== 'object' || Array.isArray(jointsIn)) {
    warnings.push('joints: must be an object; ignored');
    jointsIn = {};
  }
  const joints = {};
  for (const [key, raw] of Object.entries(jointsIn)) {
    const control = table[key];
    if (!control) {
      warnings.push(`joints.${key}: unknown joint; dropped`);
      continue;
    }
    if (!isNumber(raw)) {
      warnings.push(`joints.${key}: not a finite number; dropped`);
      continue;
    }
    const lo = Number(control.min);
    const hi = Number(control.max);
    const value = Number(raw);
    const clamped = clamp(value, lo, hi);
    if (clamped !== value) {
      warnings.push(`joints.${key}: ${fmt(value)} clamped to ${fmt(clamped)}`);
    }
    joints[key] = clamped;
  }

  const headClamp = spec.head_clamp || {};
  for (const [axis, limitRaw] of Object.entries(headClamp)) {
    const limit = Number(limitRaw);
    const head = joints[`head.${axis}`] ?? 0;
    const neck = joints[`neck.${axis}`] ?? 0;
    const total = head + neck;
    if (Math.abs(total) > limit && total !== 0) {
      const scale = limit / Math.abs(total);
      joints[`head.${axis}`] = head * scale;
      joints[`neck.${axis}`] = neck * scale;
      warnings.push(`head+neck ${axis}: ${fmt(total)} clamped to ${fmt(limit)}`);
    }
  }

  const hands = cleanHands(pose.hands, handLibrary, warnings);

  let expressionsIn = pose.expressions || {};
  if (!expressionsIn || typeof expressionsIn !== 'object' || Array.isArray(expressionsIn)) {
    warnings.push('expressions: must be an object; ignored');
    expressionsIn = {};
  }
  const expressions = {};
  for (const [name, raw] of Object.entries(expressionsIn)) {
    if (expressionsAllowed !== null && !expressionsAllowed.has(name)) {
      warnings.push(`expressions.${name}: not on this model; dropped`);
      continue;
    }
    if (!isNumber(raw)) {
      warnings.push(`expressions.${name}: not a finite number; dropped`);
      continue;
    }
    const value = Number(raw);
    const clamped = clamp(value, 0, 1);
    if (clamped !== value) {
      warnings.push(`expressions.${name}: ${fmt(value)} clamped to ${fmt(clamped)}`);
    }
    expressions[name] = clamped;
  }

  let gazeIn = pose.gaze || {};
  if (!gazeIn || typeof gazeIn !== 'object' || Array.isArray(gazeIn)) {
    warnings.push('gaze: must be an object; ignored');
    gazeIn = {};
  }
  const gaze = {};
  for (const axis of ['yaw', 'pitch']) {
    if (!(axis in gazeIn)) continue;
    const raw = gazeIn[axis];
    if (!isNumber(raw)) {
      warnings.push(`gaze.${axis}: not a finite number; dropped`);
      continue;
    }
    const value = Number(raw);
    const clamped = clamp(value, -1, 1);
    if (clamped !== value) {
      warnings.push(`gaze.${axis}: ${fmt(value)} clamped to ${fmt(clamped)}`);
    }
    gaze[axis] = clamped;
  }

  const clean = {
    version: BODY_SPEC_VERSION,
    joints,
    hands,
    expressions,
    gaze,
  };
  if (typeof pose.name === 'string' && pose.name.trim()) {
    clean.name = pose.name.trim().slice(0, 80);
  }
  return { pose: clean, warnings };
}

function emitMissingBoneNotices(missing, notices) {
  if (!missing.length) return;
  if (Array.isArray(notices)) {
    notices.push(...missing);
    return;
  }
  if (typeof console !== 'undefined' && console.warn) {
    console.warn(
      '[pose] skips humanoid bone(s) missing from this model: ' +
        missing.join('; '),
    );
  }
}

function handBoneDegrees(curls, side, handLibrary, available, missing) {
  const out = {};
  const axis = handLibrary.axis || 'z';
  const sign = Number(handLibrary.sign ?? 1);
  for (const [finger, joints] of Object.entries(HAND_CHAINS)) {
    const curl = Number(curls[finger] || 0);
    for (const [jointKey, suffix] of joints) {
      const bone = `${side}${finger}${suffix}`;
      if (available && !available.has(bone)) {
        if (Array.isArray(missing)) {
          missing.push(
            `hands.${side}.${finger}: humanoid bone '${bone}' ` +
              'missing from this model; skipped',
          );
        }
        continue;
      }
      const degrees = curl * Number((handLibrary.joint_max_deg || {})[jointKey] || 0);
      if (degrees === 0) continue;
      const radians = (sign * degrees * Math.PI) / 180;
      out[bone] = {
        x: axis === 'x' ? radians : 0,
        y: axis === 'y' ? radians : 0,
        z: axis === 'z' ? radians : 0,
      };
    }
  }
  return out;
}

export function poseToBoneDegrees(pose, spec, options = {}) {
  const handLibrary = options.handLibrary;
  const available = options.available || null;
  const notices = Array.isArray(options.notices) ? options.notices : null;
  const missing = [];
  const table = controlTable(spec);
  const bones = {};
  const joints = pose.joints || {};
  for (const [key, raw] of Object.entries(joints)) {
    const control = table[key];
    if (!control || !isNumber(raw)) continue;
    const value = Number(raw);
    for (const mapping of control.bones || []) {
      if (!mapping || typeof mapping !== 'object') continue;
      const bone = String(mapping.bone || '');
      const axis = String(mapping.axis || 'x');
      if (!bone || !['x', 'y', 'z'].includes(axis)) continue;
      if (available && !available.has(bone)) {
        missing.push(
          `joints.${key}: humanoid bone '${bone}' ` +
            'missing from this model; skipped',
        );
        continue;
      }
      const amount =
        value * Number(mapping.sign ?? 1) * Number(mapping.weight ?? 1);
      const axes = bones[bone] || (bones[bone] = { x: 0, y: 0, z: 0 });
      axes[axis] += amount;
    }
  }
  const hands = pose.hands || {};
  for (const side of SIDES) {
    const curls = hands[side];
    if (!curls || typeof curls !== 'object') continue;
    for (const [bone, axes] of Object.entries(
      handBoneDegrees(curls, side, handLibrary, available, missing),
    )) {
      const out = bones[bone] || (bones[bone] = { x: 0, y: 0, z: 0 });
      out.x += (axes.x * 180) / Math.PI;
      out.y += (axes.y * 180) / Math.PI;
      out.z += (axes.z * 180) / Math.PI;
    }
  }
  emitMissingBoneNotices(missing, notices);
  return bones;
}

function restAxes(restPose) {
  const out = {};
  if (!restPose || typeof restPose !== 'object') return out;
  for (const [bone, axes] of Object.entries(restPose)) {
    if (!axes || typeof axes !== 'object') continue;
    const clean = {};
    for (const axis of ['x', 'y', 'z']) {
      if (isNumber(axes[axis])) clean[axis] = Number(axes[axis]);
    }
    out[bone] = clean;
  }
  return out;
}

export function composeBoneDegrees(pose, restPose, spec, options = {}) {
  const offsets = poseToBoneDegrees(pose, spec, options);
  const available = options.available || null;
  const notices = Array.isArray(options.notices) ? options.notices : null;
  const rest = restAxes(restPose);
  const limits = spec.arm_limits || {};
  const out = {};
  const missingRest = [];
  const bones = new Set([...Object.keys(offsets), ...Object.keys(rest)]);
  for (const bone of bones) {
    if (available && !available.has(bone)) {
      if (Object.prototype.hasOwnProperty.call(rest, bone)) {
        missingRest.push(
          `rest_pose: humanoid bone '${bone}' ` +
            'missing from this model; skipped',
        );
      }
      continue;
    }
    const axes = { x: 0, y: 0, z: 0 };
    for (const axis of ['x', 'y', 'z']) {
      axes[axis] =
        Number((rest[bone] || {})[axis] ?? 0) + Number((offsets[bone] || {})[axis] ?? 0);
    }
    let joint = '';
    for (const suffix of ['UpperArm', 'LowerArm', 'Hand']) {
      if (bone.endsWith(suffix)) {
        joint = suffix;
        break;
      }
    }
    if (joint && limits[joint]) {
      for (const axis of ['x', 'y', 'z']) {
        const hi = Number(limits[joint][axis] ?? 180);
        axes[axis] = clamp(axes[axis], -hi, hi);
      }
    }
    out[bone] = axes;
  }
  emitMissingBoneNotices(missingRest.sort(), notices);
  return out;
}

export function ease(name, u) {
  u = clamp(u, 0, 1);
  if (name === 'step') return u < 1 ? 0 : 1;
  if (name === 'ease_in') return u * u;
  if (name === 'ease_out') return 1 - (1 - u) * (1 - u);
  if (name === 'smooth') return u * u * (3 - 2 * u);
  return u;
}

export function normalizeTimeline(data) {
  if (Array.isArray(data)) {
    return { version: BODY_SPEC_VERSION, keys: [...data] };
  }
  if (!data || typeof data !== 'object') {
    throw new BodySpecError('Timeline must be a list or an object');
  }
  if (!Array.isArray(data.keys)) {
    throw new BodySpecError("Timeline needs a 'keys' list");
  }
  const out = {
    version: Number(data.version ?? BODY_SPEC_VERSION) || BODY_SPEC_VERSION,
    keys: [...data.keys],
  };
  for (const key of ['name', 'description', 'tags', 'when_to_use']) {
    if (key in data) out[key] = data[key];
  }
  return out;
}

export function validateTimeline(data, spec, options = {}) {
  const timeline = normalizeTimeline(data);
  const warnings = [];
  if (timeline.version !== BODY_SPEC_VERSION) {
    warnings.push(
      `timeline.version ${timeline.version}: expected ${BODY_SPEC_VERSION}; coerced`,
    );
    timeline.version = BODY_SPEC_VERSION;
  }
  const cleanKeys = [];
  (timeline.keys || []).forEach((key, index) => {
    if (!key || typeof key !== 'object' || Array.isArray(key)) {
      warnings.push(`keys[${index}]: not an object; dropped`);
      return;
    }
    const t = key.t;
    if (!isNumber(t) || Number(t) < 0) {
      warnings.push(`keys[${index}].t: invalid; dropped`);
      return;
    }
    let easeName = String(key.ease || 'smooth');
    if (!EASE_NAMES.includes(easeName)) {
      warnings.push(`keys[${index}].ease '${easeName}': using smooth`);
      easeName = 'smooth';
    }
    const { pose, warnings: poseWarnings } = validatePose(
      key.pose || {},
      spec,
      options,
    );
    for (const warning of poseWarnings) warnings.push(`keys[${index}].${warning}`);
    cleanKeys.push({ t: Number(t), ease: easeName, pose });
  });
  cleanKeys.sort((a, b) => a.t - b.t);
  if (!cleanKeys.length) {
    warnings.push('timeline has no valid keys');
    cleanKeys.push({
      t: 0,
      ease: 'smooth',
      pose: validatePose({}, spec, options).pose,
    });
  }
  timeline.keys = cleanKeys;
  timeline.duration = cleanKeys[cleanKeys.length - 1].t;
  return { timeline, warnings };
}

function poseVector(pose, spec) {
  const joints = {};
  for (const [part, control, cfg] of iterControls(spec)) {
    joints[`${part}.${control}`] = defaultJoint(cfg);
  }
  for (const [key, value] of Object.entries(pose.joints || {})) {
    if (key in joints && isNumber(value)) joints[key] = Number(value);
  }
  const expressions = {};
  for (const [name, value] of Object.entries(pose.expressions || {})) {
    if (isNumber(value)) expressions[name] = Number(value);
  }
  const gaze = { yaw: 0, pitch: 0 };
  for (const axis of ['yaw', 'pitch']) {
    const value = (pose.gaze || {})[axis];
    if (isNumber(value)) gaze[axis] = Number(value);
  }
  return { joints, expressions, gaze };
}

function handsAsCurls(pose, handLibrary) {
  const out = {};
  for (const side of SIDES) {
    const curls = handCurls((pose.hands || {})[side], handLibrary);
    if (curls !== null) out[side] = curls;
  }
  return out;
}

export function sampleTimeline(timelineRaw, t, spec, options = {}) {
  const handLibrary = options.handLibrary;
  const timeline = normalizeTimeline(timelineRaw);
  const keys = timeline.keys || [];
  if (!keys.length) return validatePose({}, spec, options).pose;
  t = Number(t);
  if (t <= Number(keys[0].t)) {
    return validatePose(keys[0].pose || {}, spec, options).pose;
  }
  if (t >= Number(keys[keys.length - 1].t)) {
    return validatePose(keys[keys.length - 1].pose || {}, spec, options).pose;
  }
  let index = 0;
  for (let i = 0; i < keys.length - 1; i += 1) {
    if (Number(keys[i].t) <= t && t <= Number(keys[i + 1].t)) {
      index = i;
      break;
    }
  }
  const a = keys[index];
  const b = keys[index + 1];
  const span = Number(b.t) - Number(a.t) || 1;
  const u = ease(String(b.ease || 'smooth'), (t - Number(a.t)) / span);
  const pa = validatePose(a.pose || {}, spec, options).pose;
  const pb = validatePose(b.pose || {}, spec, options).pose;
  const va = poseVector(pa, spec);
  const vb = poseVector(pb, spec);
  const joints = {};
  for (const key of Object.keys(va.joints)) {
    const left = va.joints[key];
    const right = vb.joints[key] ?? 0;
    joints[key] = left + (right - left) * u;
  }
  const expressions = {};
  for (const key of new Set([
    ...Object.keys(va.expressions),
    ...Object.keys(vb.expressions),
  ])) {
    const left = va.expressions[key] ?? 0;
    const right = vb.expressions[key] ?? 0;
    expressions[key] = left + (right - left) * u;
  }
  const gaze = {};
  for (const axis of ['yaw', 'pitch']) {
    gaze[axis] = va.gaze[axis] + (vb.gaze[axis] - va.gaze[axis]) * u;
  }
  const ha = handsAsCurls(pa, handLibrary);
  const hb = handsAsCurls(pb, handLibrary);
  const hands = {};
  for (const side of SIDES) {
    const ca = ha[side] || Object.fromEntries(FINGER_NAMES.map((f) => [f, 0]));
    const cb = hb[side] || ca;
    hands[side] = {};
    for (const finger of FINGER_NAMES) {
      const left = Number(ca[finger] ?? 0);
      const right = Number(cb[finger] ?? left);
      hands[side][finger] = left + (right - left) * u;
    }
  }
  const pose = {
    version: BODY_SPEC_VERSION,
    joints,
    hands,
    expressions,
    gaze,
  };
  return validatePose(pose, spec, options).pose;
}

export function limitPoseSpeed(previous, current, dt, maxSpeedDegS = 540) {
  dt = Math.max(0, Number(dt));
  if (dt <= 0 || maxSpeedDegS <= 0) return { ...current };
  const limit = Number(maxSpeedDegS) * dt;
  const prev = previous.joints || {};
  const joints = { ...(current.joints || {}) };
  let largest = 0;
  for (const [key, value] of Object.entries(joints)) {
    if (!isNumber(value)) continue;
    largest = Math.max(largest, Math.abs(Number(value) - Number(prev[key] ?? 0)));
  }
  if (largest <= limit || largest === 0) return { ...current };
  const scale = limit / largest;
  const next = {};
  for (const [key, value] of Object.entries(joints)) {
    next[key] = isNumber(value)
      ? Number(prev[key] ?? 0) + (Number(value) - Number(prev[key] ?? 0)) * scale
      : value;
  }
  return { ...current, joints: next };
}

const vec3Distance = (a, b) =>
  Math.sqrt(
    (Number(a[0]) - Number(b[0])) ** 2 +
      (Number(a[1]) - Number(b[1])) ** 2 +
      (Number(a[2]) - Number(b[2])) ** 2,
  );

export function collisionViolations(positions, spec) {
  const cfg = spec.collision || {};
  const headLimit = Number(cfg.head_clearance_m ?? 0.05);
  const torsoLimit = Number(cfg.torso_clearance_m ?? 0.04);
  const headBones = ['head', 'neck'];
  const torsoBones = ['chest', 'upperChest', 'hips'];
  const armSuffixes = [
    'UpperArm',
    'LowerArm',
    'Hand',
    'IndexDistal',
    'MiddleDistal',
    'RingDistal',
    'LittleDistal',
    'ThumbDistal',
  ];
  const armBones = [];
  for (const side of SIDES) {
    for (const suffix of armSuffixes) armBones.push(`${side}${suffix}`);
  }
  const out = [];
  for (const arm of armBones) {
    if (!(arm in positions)) continue;
    const targets = [
      ...headBones.map((bone) => [bone, headLimit]),
      ...torsoBones.map((bone) => [bone, torsoLimit]),
    ];
    for (const [target, limit] of targets) {
      if (!(target in positions)) continue;
      const distance = vec3Distance(positions[arm], positions[target]);
      if (distance < limit) {
        out.push({
          a: arm,
          b: target,
          distance: Number(distance.toFixed(5)),
          threshold: limit,
        });
      }
    }
  }
  return out;
}
