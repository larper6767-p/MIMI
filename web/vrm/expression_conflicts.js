// Shared expression conflict measurement / override normalization.
// Extracted from avatar.js (Step 16i) so Studio's Photo Booth can reuse the
// measured morph projection coefficients without hard-coded expression names.

export function buildMorphReference(vrm, names) {
  const refs = new Map();
  const manager = vrm && vrm.expressionManager;
  if (!manager) return refs;
  for (const name of names) {
    const e = manager.getExpression(name);
    if (!e) continue;
    for (const bind of e.binds) {
      if (!Array.isArray(bind.primitives) || typeof bind.index !== 'number') {
        continue;
      }
      for (const mesh of bind.primitives) {
        const attr = (mesh.geometry.morphAttributes.position || [])[bind.index];
        if (!attr) continue;
        let entry = refs.get(mesh.uuid);
        if (!entry) {
          entry = { mesh, vectors: new Float32Array(attr.count * 3) };
          refs.set(mesh.uuid, entry);
        }
        for (let v = 0; v < attr.count; v += 1) {
          entry.vectors[v * 3] += attr.getX(v) * bind.weight;
          entry.vectors[v * 3 + 1] += attr.getY(v) * bind.weight;
          entry.vectors[v * 3 + 2] += attr.getZ(v) * bind.weight;
        }
      }
    }
  }
  return refs;
}

export function projectionRatio(mesh, index, weight, refs) {
  const entry = refs.get(mesh.uuid);
  if (!entry) return 0;
  const attr = (mesh.geometry.morphAttributes.position || [])[index];
  if (!attr) return 0;
  let numerator = 0;
  let denominator = 0;
  for (let v = 0; v < attr.count; v += 1) {
    const rx = entry.vectors[v * 3];
    const ry = entry.vectors[v * 3 + 1];
    const rz = entry.vectors[v * 3 + 2];
    if (!rx && !ry && !rz) continue;
    numerator += weight * (attr.getX(v) * rx + attr.getY(v) * ry + attr.getZ(v) * rz);
    denominator += rx * rx + ry * ry + rz * rz;
  }
  return denominator ? numerator / denominator : 0;
}

export function measureExpressionConflicts(vrm) {
  const manager = vrm && vrm.expressionManager;
  if (!manager) return {};
  const blinkRefs = buildMorphReference(vrm, ['blink']);
  const mouthRefs = buildMorphReference(vrm, ['aa']);
  const out = {};
  for (const e of manager.expressions) {
    let eye = 0;
    let mouth = 0;
    for (const bind of e.binds) {
      if (!Array.isArray(bind.primitives) || typeof bind.index !== 'number') {
        continue;
      }
      for (const mesh of bind.primitives) {
        eye = Math.max(eye, projectionRatio(mesh, bind.index, bind.weight, blinkRefs));
        mouth = Math.max(mouth, projectionRatio(mesh, bind.index, bind.weight, mouthRefs));
      }
    }
    out[e.expressionName] = {
      eye: Math.round(Math.max(0, eye) * 1e4) / 1e4,
      mouth: Math.round(Math.max(0, mouth) * 1e4) / 1e4,
    };
  }
  return out;
}

// Blink and the visemes must never be suppressed by another expression.  VRM
// 1.0 presets can carry overrideBlink/overrideMouth = 'block', which makes
// three-vrm scale blink/mouth by (1 - weight) - the "eyes closed, mouth pinned"
// report.  Keep overrideLookAt untouched (gaze is a separate feature).
export function normalizeExpressionOverrides(vrm) {
  const manager = vrm && vrm.expressionManager;
  if (!manager) return { normalized: 0, expressions: [] };
  const protectedNames = new Set([
    'blink', 'blinkLeft', 'blinkRight',
    'aa', 'ih', 'ou', 'ee', 'oh',
    'lookLeft', 'lookRight', 'lookUp', 'lookDown',
  ]);
  const changed = [];
  for (const e of manager.expressions) {
    if (protectedNames.has(e.expressionName)) continue;
    let touched = false;
    if (e.overrideBlink !== 'none') {
      e.overrideBlink = 'none';
      touched = true;
    }
    if (e.overrideMouth !== 'none') {
      e.overrideMouth = 'none';
      touched = true;
    }
    if (touched) changed.push(e.expressionName);
  }
  return { normalized: changed.length, expressions: changed };
}

export const PROTECTED_EYE_EXPRESSIONS = new Set([
  'blink', 'blinkLeft', 'blinkRight',
]);
export const MOUTH_VISEME_EXPRESSIONS = new Set([
  'aa', 'ih', 'ou', 'ee', 'oh',
]);
export const DEFAULT_FACE_CAPS = Object.freeze({
  eyeCloseMax: 0.15,
  mouthOpenMax: 0.35,
  speakingMouthBudget: 0.08,
  visemeSumMax: 1.0,
});

// Model-agnostic effective-output cap derived from measured morph conflict
// ratios (never hardcoded model expression weights).  Blink reflexes are never
// scaled; combined morphs (happy/surprised/relaxed/...) are scaled down if
// their summed eye-closure or mouth-opening exceeds the configured budgets; and
// viseme sums are clamped and attenuated so combined morphs + visemes cannot
// stack past the effective mouth ceiling.
export function applyEffectiveFaceCaps(rawWeights, conflicts = {}, options = {}) {
  const eyeCloseMax = Math.max(
    0,
    Math.min(1, Number.isFinite(Number(options.eyeCloseMax)) ? Number(options.eyeCloseMax) : DEFAULT_FACE_CAPS.eyeCloseMax),
  );
  const mouthOpenMax = Math.max(
    0,
    Number.isFinite(Number(options.mouthOpenMax)) ? Number(options.mouthOpenMax) : DEFAULT_FACE_CAPS.mouthOpenMax,
  );
  const speakingMouthBudget = Math.max(
    0,
    Number.isFinite(Number(options.speakingMouthBudget)) ? Number(options.speakingMouthBudget) : DEFAULT_FACE_CAPS.speakingMouthBudget,
  );
  const visemeSumMax = Math.max(
    0,
    Math.min(1, Number.isFinite(Number(options.visemeSumMax)) ? Number(options.visemeSumMax) : DEFAULT_FACE_CAPS.visemeSumMax),
  );
  const enforceCombined = options.enforceCombined !== false;

  const blinks = {};
  const visemes = {};
  const combined = {};
  let visemeRawSum = 0;

  for (const [name, raw] of Object.entries(rawWeights || {})) {
    const w = Number(raw);
    if (!Number.isFinite(w) || w <= 0) continue;
    const clamped = Math.max(0, Math.min(1, w));
    if (PROTECTED_EYE_EXPRESSIONS.has(name)) {
      blinks[name] = clamped;
    } else if (MOUTH_VISEME_EXPRESSIONS.has(name)) {
      visemes[name] = clamped;
      visemeRawSum += clamped;
    } else {
      combined[name] = clamped;
    }
  }

  // Clamp raw viseme sum (e.g. aa+ih+ou+ee+oh <= visemeSumMax).
  if (visemeRawSum > visemeSumMax && visemeRawSum > 1e-9) {
    const vs = visemeSumMax / visemeRawSum;
    for (const name of Object.keys(visemes)) visemes[name] *= vs;
    visemeRawSum = visemeSumMax;
  }

  // Compute effective mouth load from active visemes.
  let visemeMouth = 0;
  for (const [name, w] of Object.entries(visemes)) {
    const c = (conflicts && conflicts[name]) || {};
    const m = Math.max(0, Number(c.mouth) || 0) || 1.0;
    visemeMouth += w * m;
  }

  // Scale combined morphs if their summed eye-closure or mouth-opening exceeds
  // the effective budget.  When visemes are active (speaking), combined morphs
  // share the tighter speakingMouthBudget so lip-sync owns the mouth.
  if (enforceCombined) {
    let eyeLoad = 0;
    let mouthLoad = 0;
    for (const [name, w] of Object.entries(combined)) {
      const c = (conflicts && conflicts[name]) || {};
      eyeLoad += w * Math.max(0, Number(c.eye) || 0);
      mouthLoad += w * Math.max(0, Number(c.mouth) || 0);
    }
    const mouthBudget = visemeRawSum > 1e-4 ? speakingMouthBudget : mouthOpenMax;
    if (eyeLoad > eyeCloseMax && eyeLoad > 1e-9) {
      const scale = eyeCloseMax / eyeLoad;
      for (const [name, w] of Object.entries(combined)) {
        const c = (conflicts && conflicts[name]) || {};
        if ((Number(c.eye) || 0) > 0) combined[name] = w * scale;
      }
      // Recompute mouthLoad after eye scaling before checking mouth cap.
      mouthLoad = 0;
      for (const [name, w] of Object.entries(combined)) {
        const c = (conflicts && conflicts[name]) || {};
        mouthLoad += w * Math.max(0, Number(c.mouth) || 0);
      }
    }
    if (mouthLoad > mouthBudget && mouthLoad > 1e-9) {
      const scale = mouthBudget / mouthLoad;
      for (const [name, w] of Object.entries(combined)) {
        const c = (conflicts && conflicts[name]) || {};
        if ((Number(c.mouth) || 0) > 0) combined[name] = w * scale;
      }
    }

    // Recompute combined mouth load and attenuate visemes if combined + viseme
    // would exceed the effective ceiling (while preserving lip-sync headroom).
    let finalCombinedMouth = 0;
    for (const [name, w] of Object.entries(combined)) {
      const c = (conflicts && conflicts[name]) || {};
      finalCombinedMouth += w * Math.max(0, Number(c.mouth) || 0);
    }
    const totalCeiling = Math.max(mouthOpenMax, visemeSumMax);
    if (visemeMouth > 1e-9 && finalCombinedMouth + visemeMouth > totalCeiling) {
      const allowedViseme = Math.max(0, totalCeiling - finalCombinedMouth);
      const scale = allowedViseme / visemeMouth;
      for (const name of Object.keys(visemes)) visemes[name] *= scale;
    }
  }

  const out = {};
  for (const src of [combined, visemes, blinks]) {
    for (const [name, w] of Object.entries(src)) {
      if (w > 1e-6) out[name] = w;
    }
  }
  return out;
}

