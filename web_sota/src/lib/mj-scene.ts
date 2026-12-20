// Builds the Three.js scene graph for a MuJoCo model. No WebGL here, so it runs under bun test.
//
// Frames: MuJoCo is Z-up and writes quaternions as (w, x, y, z); Three.js is Y-up and wants
// (x, y, z, w). Everything MuJoCo lives under one root group rotated -90 degrees about X, so
// positions and geometry stay in MuJoCo coordinates and only quaternions are reordered.
import * as THREE from "three";

export interface GeomSpec {
  name: string;
  type: string; // plane | sphere | capsule | ellipsoid | cylinder | box | mesh | ...
  body: number;
  size: number[];
  pos: number[];
  quat: number[]; // w x y z
  rgba: number[];
  mesh: number;
}

export interface SimMeta {
  body_names: string[];
  body_parents: number[];
  joint_names: string[];
  actuator_names: string[];
  geoms?: GeomSpec[];
  has_meshes?: boolean;
}

export interface SimState {
  time?: number;
  step?: number;
  body_positions: number[][];
  body_orientations: number[][];
  qpos?: number[];
}

export type MeshData = Record<string, { vert: number[]; face: number[] }>;

export interface MjModelView {
  root: THREE.Group;
  bodies: THREE.Group[];
  hasPlane: boolean;
}

const MARKER_COLORS = [0x4fc3f7, 0x81c784, 0xffb74d, 0xe57373, 0xba68c8, 0x4dd0e1, 0xaed581, 0xffd54f];
const INFINITE_PLANE = 50;

export function mjQuatToThree(q: number[]): [number, number, number, number] {
  return [q[1], q[2], q[3], q[0]];
}

function geometryFor(g: GeomSpec, meshes: MeshData): THREE.BufferGeometry | null {
  const [a, b, c] = g.size;
  switch (g.type) {
    case "sphere":
      return new THREE.SphereGeometry(a, 24, 16);
    case "capsule":
      // Three builds capsules and cylinders along Y; MuJoCo's run along Z.
      return new THREE.CapsuleGeometry(a, 2 * b, 8, 16).rotateX(Math.PI / 2);
    case "cylinder":
      return new THREE.CylinderGeometry(a, a, 2 * b, 24).rotateX(Math.PI / 2);
    case "box":
      return new THREE.BoxGeometry(2 * a, 2 * b, 2 * c);
    case "ellipsoid":
      return new THREE.SphereGeometry(1, 24, 16).scale(a, b, c);
    case "plane":
      // PlaneGeometry lies in XY facing +Z, which is MuJoCo's plane. Size 0 means infinite.
      return new THREE.PlaneGeometry(2 * (a || INFINITE_PLANE), 2 * (b || INFINITE_PLANE));
    case "mesh": {
      const data = meshes[String(g.mesh)];
      if (!data) return null;
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(data.vert, 3));
      geo.setIndex(data.face);
      geo.computeVertexNormals();
      return geo;
    }
    default:
      return null; // hfield, sdf, flex: not drawn
  }
}

export function buildModel(meta: SimMeta, meshes: MeshData): MjModelView {
  const root = new THREE.Group();
  root.rotation.x = -Math.PI / 2;
  const bodies = meta.body_names.map(() => {
    const group = new THREE.Group();
    root.add(group);
    return group;
  });
  let hasPlane = false;

  if (!meta.geoms) {
    // Job started by an older runner: no geometry, so mark each body.
    bodies.forEach((body, i) => {
      const mat = new THREE.MeshStandardMaterial({ color: MARKER_COLORS[i % MARKER_COLORS.length] });
      body.add(new THREE.Mesh(new THREE.SphereGeometry(i === 0 ? 0.08 : 0.04, 12, 12), mat));
    });
    return { root, bodies, hasPlane };
  }

  for (const g of meta.geoms) {
    const body = bodies[g.body];
    const geometry = geometryFor(g, meshes);
    if (!body || !geometry) continue;
    const [r, gr, bl, alpha] = g.rgba;
    const material = new THREE.MeshStandardMaterial({
      color: new THREE.Color().setRGB(r, gr, bl),
      transparent: alpha < 1,
      opacity: alpha,
      metalness: 0.1,
      roughness: 0.7,
      side: g.type === "plane" || g.type === "mesh" ? THREE.DoubleSide : THREE.FrontSide,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.name = g.name;
    mesh.position.set(g.pos[0], g.pos[1], g.pos[2]);
    mesh.quaternion.set(...mjQuatToThree(g.quat));
    mesh.castShadow = g.type !== "plane";
    mesh.receiveShadow = true;
    body.add(mesh);
    if (g.type === "plane") hasPlane = true;
  }
  return { root, bodies, hasPlane };
}

export function applyState(model: MjModelView, state: SimState) {
  const pos = state.body_positions;
  const quat = state.body_orientations;
  for (let i = 0; i < model.bodies.length && i < pos.length; i++) {
    model.bodies[i].position.set(pos[i][0], pos[i][1], pos[i][2]);
    if (quat && i < quat.length) model.bodies[i].quaternion.set(...mjQuatToThree(quat[i]));
  }
}

export function disposeModel(model: MjModelView) {
  model.root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (mesh.isMesh) {
      mesh.geometry.dispose();
      (mesh.material as THREE.Material).dispose();
    }
  });
  model.root.removeFromParent();
}
