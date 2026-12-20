import * as THREE from "three";
// @ts-expect-error
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls";

import { type Assets, EMPTY_ASSETS } from "./mj-assets";
import {
  applyState,
  buildModel,
  disposeModel,
  frameBox,
  type MjModelView,
  type SimMeta,
  type SimState,
} from "./mj-scene";

export type { Assets, SimMeta, SimState };

export class SimRenderer {
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  renderer: THREE.WebGLRenderer;
  model: MjModelView | null = null;
  grid: THREE.GridHelper;
  ground: THREE.Mesh;
  private framed = false;
  container: HTMLElement;
  animFrame = 0;
  meta: SimMeta | null = null;

  constructor(container: HTMLElement) {
    this.container = container;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0a0a1a);

    this.camera = new THREE.PerspectiveCamera(50, container.clientWidth / container.clientHeight, 0.1, 100);
    this.camera.position.set(4, 3, 5);
    this.camera.lookAt(0, 0, 0);

    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setSize(container.clientWidth, container.clientHeight);
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.1;
    this.controls.target.set(0, 0.5, 0);

    const ambient = new THREE.AmbientLight(0x404060);
    this.scene.add(ambient);
    const dir = new THREE.DirectionalLight(0xffffff, 1.5);
    dir.position.set(5, 10, 7);
    dir.castShadow = true;
    // Without a bias, meshes shadow themselves in stripes.
    dir.shadow.bias = -0.0005;
    dir.shadow.normalBias = 0.02;
    dir.shadow.mapSize.set(2048, 2048);
    this.scene.add(dir);
    const fill = new THREE.DirectionalLight(0x4488ff, 0.5);
    fill.position.set(-3, 2, -4);
    this.scene.add(fill);

    this.grid = new THREE.GridHelper(10, 20, 0x444466, 0x333355);
    this.scene.add(this.grid);

    const geo = new THREE.PlaneGeometry(10, 10);
    const mat = new THREE.MeshStandardMaterial({
      color: 0x1a1a2e,
      transparent: true,
      opacity: 0.6,
      side: THREE.DoubleSide,
    });
    this.ground = new THREE.Mesh(geo, mat);
    this.ground.rotation.x = -Math.PI / 2;
    this.ground.position.y = -0.01;
    this.scene.add(this.ground);

    window.addEventListener("resize", this._onResize);
  }

  private _onResize = () => {
    const w = this.container.clientWidth;
    const h = this.container.clientHeight;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  };

  buildScene(meta: SimMeta, assets: Assets = EMPTY_ASSETS) {
    this.meta = meta;
    this._clearModel();
    this.model = buildModel(meta, assets);
    this.scene.add(this.model.root);
    // The model's own floor replaces the placeholder ground.
    this.ground.visible = !this.model.hasPlane;
    this.grid.visible = !this.model.hasPlane;
    this.framed = false;
  }

  private _clearModel() {
    if (this.model) disposeModel(this.model);
    this.model = null;
  }

  // Point the camera at the moving bodies (not the floor) the first time a state arrives.
  private _frame() {
    if (!this.model) return;
    const box = frameBox(this.model);
    if (box.isEmpty()) return;
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(box.getSize(new THREE.Vector3()).length() / 2, 0.2);
    this.controls.target.copy(center);
    this.camera.position.copy(center).add(new THREE.Vector3(1.2, 0.8, 1.6).multiplyScalar(radius * 1.6));
    this.framed = true;
  }

  updateState(state: SimState) {
    if (!this.model) return;
    applyState(this.model, state);
    if (!this.framed) this._frame();
  }

  startLoop() {
    const loop = () => {
      this.animFrame = requestAnimationFrame(loop);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    loop();
  }

  stopLoop() {
    cancelAnimationFrame(this.animFrame);
  }

  destroy() {
    this.stopLoop();
    this._clearModel();
    this.scene.remove(this.ground);
    this.ground.geometry.dispose();
    (this.ground.material as THREE.Material).dispose();
    this.renderer.dispose();
    this.container.removeChild(this.renderer.domElement);
    window.removeEventListener("resize", this._onResize);
  }
}
