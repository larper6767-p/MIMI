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
