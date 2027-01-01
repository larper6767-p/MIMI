import { createViewport, createLoader, prepareModel, frameAvatar, releaseModel } from './viewport.js';

// This scene never registers with the desktop renderer or Studio's editor state.
export async function inspect(canvas, bytes, signal, reset) {
  signal.throwIfAborted();
  const { renderer, camera, scene, orbit } = createViewport(canvas);
  let avatar;
  let observer;
  let frame = 0;
  let disposed = false;

  function dispose() {
    if (disposed) return;
    disposed = true;
    cancelAnimationFrame(frame);
    observer?.disconnect();
    orbit.dispose();
    reset.onclick = null;
    if (avatar) {
      scene.remove(avatar.scene);
      releaseModel(avatar);
    }
    scene.traverse(object => {
      object.geometry?.dispose();
      const materials = Array.isArray(object.material) ? object.material : [object.material];
      for (const material of materials) material?.dispose();
    });
    renderer.dispose();
    renderer.forceContextLoss();
  }

  signal.addEventListener("abort", dispose, { once: true });
  try {
    const loader = createLoader();
    loader.manager.setURLModifier(url => {
      if (/^(blob:|data:)/i.test(url)) return url;
      throw new Error("Only embedded VRM resources are supported.");
    });
    let failedResources = 0;
    loader.manager.onError = () => { failedResources++; };
    const gltf = await loader.parseAsync(bytes, "");
    avatar = gltf.userData.vrm;
    if (!avatar) {
      releaseModel(gltf);
      throw new Error("This file has no renderable VRM.");
    }
    if (disposed) {
      releaseModel(avatar);
      signal.throwIfAborted();
    }
    prepareModel(avatar);
    scene.add(avatar.scene);
    avatar.update(0);
    orbit.enableDamping = false;
    function draw() {
      if (disposed || frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        renderer.render(scene, camera);
      });
    }
    function resize() {
      const { clientWidth: width, clientHeight: height } = canvas;
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      draw();
    }
    function fit() {
      orbit.reset();
      frameAvatar(avatar, camera, orbit);
      draw();
    }
    resize();
    fit();
    observer = new ResizeObserver(resize);
    observer.observe(canvas);
    reset.onclick = fit;
    orbit.addEventListener("change", draw);
    renderer.render(scene, camera);
    let triangles = 0;
    let vertices = 0;
    avatar.scene.traverse(object => {
      if (!object.isMesh) return;
      const geometry = object.geometry;
      vertices += geometry.attributes.position?.count || 0;
      triangles += Math.floor((geometry.index?.count ?? geometry.attributes.position?.count ?? 0) / 3);
    });
    const bones = avatar.humanoid.humanBones;
    const required = ["hips", "spine", "head", "leftUpperArm", "leftLowerArm", "leftHand",
      "rightUpperArm", "rightLowerArm", "rightHand", "leftUpperLeg", "leftLowerLeg", "leftFoot",
      "rightUpperLeg", "rightLowerLeg", "rightFoot"];
    const expressions = avatar.expressionManager?.expressions || [];
    return {
      triangles, vertices, failedResources, bones: Object.keys(bones),
      missing: required.filter(name => !bones[name]),
      expressions: expressions.map(item => item.expressionName),
    };
  } catch (error) {
    dispose();
    throw error;
  }
}
