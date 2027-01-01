import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

// Shared by Body Studio, Photo Booth and the temporary library preview.
export function createViewport(canvas) {
  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    // Photo Booth composites a transparent WebGL layer over an uploaded image.
    // Studio mode keeps an opaque scene background and clear alpha.
    alpha: true,
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setClearColor(0x000000, 1);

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
  return { renderer, scene, camera, grid, orbit };
}

export function createLoader() {
  const loader = new GLTFLoader(new THREE.LoadingManager());
  loader.register((parser) => new VRMLoaderPlugin(parser));
  return loader;
}

export function prepareModel(vrm) {
  if (vrm.meta?.metaVersion === '0') VRMUtils.rotateVRM0(vrm);
  try {
    VRMUtils.removeUnnecessaryVertices(vrm.scene);
  } catch (err) {
    console.debug('[studio] vertex cleanup', err);
  }
  vrm.scene.traverse((object) => {
    object.frustumCulled = false;
  });
}

export function frameAvatar(model, camera, orbit) {
  const box = new THREE.Box3().setFromObject(model.scene);
  const size = box.getSize(new THREE.Vector3());
  const center = box.getCenter(new THREE.Vector3());
  const visibleHeight = Math.max(size.y, size.x / camera.aspect);
  const distance = Math.max(visibleHeight / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))), 0.8) * 1.12;
  orbit.target.set(center.x, center.y * 0.98, center.z);
  camera.position.set(center.x, center.y, center.z + distance);
  camera.near = 0.01;
  camera.far = Math.max(20, distance * 10);
  camera.updateProjectionMatrix();
  orbit.update();
}

export function releaseModel(vrm) {
  VRMUtils.deepDispose(vrm.scene);
}
