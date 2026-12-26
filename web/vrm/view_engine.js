// Shared three.js camera rig for the main VRM page and the Studio Photo Booth.
// All state rules live in view_math.js; this module only moves vectors and the
// camera with the same conventions as avatar.js.
import * as THREE from 'three';
import { viewBasis, clampViewObject, DEFAULT_VIEW } from './view_math.js';

export * from './view_math.js';

export function updateViewBasis(state, direction, right, up) {
  const basis = viewBasis(state);
  direction.set(basis.direction.x, basis.direction.y, basis.direction.z);
  right.set(basis.right.x, basis.right.y, basis.right.z);
  up.set(basis.up.x, basis.up.y, basis.up.z);
  return basis;
}

export function computeViewTarget(
  state,
  center,
  baseDistance,
  direction,
  right,
  up,
  out = new THREE.Vector3(),
) {
  return out.copy(center)
    .addScaledVector(right, (state.panX || 0) * baseDistance)
    .addScaledVector(up, (state.panY || 0) * baseDistance)
    .addScaledVector(direction, (state.panZ || 0) * baseDistance);
}

export function placeCameraForView(camera, state, target, baseDistance, direction) {
  const distance = baseDistance * state.zoom;
  camera.position.copy(target).addScaledVector(direction, distance);
  camera.up.set(0, 1, 0);
  camera.lookAt(target);
  // Close focus needs a proportional near plane; the old fixed 0.05 clipped
  // the face at the 0.08x minimum distance.
  camera.near = Math.max(distance / 100.0, 0.005);
  camera.far = Math.max(distance * 10.0, 10.0);
  camera.updateProjectionMatrix();
}

// Convenience for callers that do not keep their own scratch vectors.
export function applyViewCamera(camera, state, center, baseDistance, scratchDirection = null) {
  const clamped = clampViewObject({ ...DEFAULT_VIEW, ...state });
  const basis = viewBasis(clamped);
  const direction = scratchDirection || new THREE.Vector3();
  direction.set(basis.direction.x, basis.direction.y, basis.direction.z);
  const target = new THREE.Vector3(
    center.x + basis.right.x * (clamped.panX || 0) * baseDistance
      + basis.up.x * (clamped.panY || 0) * baseDistance
      + basis.direction.x * (clamped.panZ || 0) * baseDistance,
    center.y + basis.right.y * (clamped.panX || 0) * baseDistance
      + basis.up.y * (clamped.panY || 0) * baseDistance
      + basis.direction.y * (clamped.panZ || 0) * baseDistance,
    center.z + basis.right.z * (clamped.panX || 0) * baseDistance
      + basis.up.z * (clamped.panY || 0) * baseDistance
      + basis.direction.z * (clamped.panZ || 0) * baseDistance,
  );
  placeCameraForView(camera, clamped, target, baseDistance, direction);
  return { target, direction };
}
