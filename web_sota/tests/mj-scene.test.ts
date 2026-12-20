// MuJoCo is Z-up with quaternions as (w, x, y, z); Three.js is Y-up with (x, y, z, w).
// Before 2026-12-20 the viewer fed MuJoCo values straight into Three.js: every model lay on its
// side, rotations were scrambled, and bodies were drawn as anonymous spheres.
import { expect, test } from "bun:test";
import * as THREE from "three";
import { applyState, buildModel, mjQuatToThree, type SimMeta } from "../src/lib/mj-scene";

const IDENT = [1, 0, 0, 0];
const meta = (geoms: SimMeta["geoms"]): SimMeta => ({
  body_names: ["world", "arm"],
  body_parents: [0, 0],
  joint_names: [],
  actuator_names: [],
  geoms,
});
const geom = (over: Record<string, unknown>) => ({
  name: "g",
  type: "sphere",
  body: 1,
  size: [0.1, 0, 0],
  pos: [0, 0, 0],
  quat: IDENT,
  rgba: [1, 0, 0, 1],
  mesh: -1,
  ...over,
});
const worldBox = (o: THREE.Object3D) => {
  o.updateWorldMatrix(true, true);
  return new THREE.Box3().setFromObject(o).getSize(new THREE.Vector3());
};
const close = (v: THREE.Vector3, want: number[]) => {
  expect(v.x).toBeCloseTo(want[0], 5);
  expect(v.y).toBeCloseTo(want[1], 5);
  expect(v.z).toBeCloseTo(want[2], 5);
};

test("quaternion is reordered from w-first to w-last", () => {
  expect(mjQuatToThree([0.1, 0.2, 0.3, 0.4])).toEqual([0.2, 0.3, 0.4, 0.1]);
});

test("a body 2 m up in MuJoCo (z) is 2 m up on screen (y)", () => {
  const model = buildModel(meta([geom({})]), {});
  applyState(model, { body_positions: [[0, 0, 0], [1, 0.5, 2]], body_orientations: [IDENT, IDENT] });
  model.root.updateWorldMatrix(true, true);
  close(model.bodies[1].getWorldPosition(new THREE.Vector3()), [1, 2, -0.5]);
});

test("an upright capsule stands along the screen's vertical axis", () => {
  const model = buildModel(meta([geom({ type: "capsule", size: [0.05, 0.3, 0] })]), {});
  applyState(model, { body_positions: [[0, 0, 0], [0, 0, 0]], body_orientations: [IDENT, IDENT] });
  close(worldBox(model.root), [0.1, 0.7, 0.1]);
});

test("a body rotated 90 degrees about MuJoCo's y axis lays its capsule along x", () => {
  const model = buildModel(meta([geom({ type: "capsule", size: [0.05, 0.3, 0] })]), {});
  const q = [Math.SQRT1_2, 0, Math.SQRT1_2, 0]; // w x y z
  applyState(model, { body_positions: [[0, 0, 0], [0, 0, 0]], body_orientations: [IDENT, q] });
  close(worldBox(model.root), [0.7, 0.1, 0.1]);
});

test("box and cylinder sizes are MuJoCo half-extents", () => {
  const box = buildModel(meta([geom({ type: "box", size: [0.1, 0.2, 0.3] })]), {});
  close(worldBox(box.root), [0.2, 0.6, 0.4]);
  const cyl = buildModel(meta([geom({ type: "cylinder", size: [0.1, 0.25, 0] })]), {});
  close(worldBox(cyl.root), [0.2, 0.5, 0.2]);
});

test("a geom keeps its offset inside the body frame and its colour", () => {
  const model = buildModel(meta([geom({ pos: [0, 0, 0.5], rgba: [0.2, 0.4, 0.8, 1] })]), {});
  model.root.updateWorldMatrix(true, true);
  const mesh = model.bodies[1].children[0] as THREE.Mesh;
  close(mesh.getWorldPosition(new THREE.Vector3()), [0, 0.5, 0]);
  const c = (mesh.material as THREE.MeshStandardMaterial).color;
  expect(c.getHexString()).toBe(new THREE.Color().setRGB(0.2, 0.4, 0.8).getHexString());
});

test("a mesh geom is built from the job's vertices and faces", () => {
  const meshes = { "3": { vert: [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 2], face: [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3] } };
  const model = buildModel(meta([geom({ type: "mesh", mesh: 3 })]), meshes);
  close(worldBox(model.root), [1, 2, 1]);
});

test("a job without geom data still shows one marker per body", () => {
  const model = buildModel({ ...meta([]), geoms: undefined }, {});
  expect(model.bodies[1].children.length).toBe(1);
});
