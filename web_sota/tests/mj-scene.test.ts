// MuJoCo is Z-up with quaternions as (w, x, y, z); Three.js is Y-up with (x, y, z, w).
// Before 2026-12-20 the viewer fed MuJoCo values straight into Three.js: every model lay on its
// side, rotations were scrambled, and bodies were drawn as anonymous spheres.
import { expect, test } from "bun:test";
import * as THREE from "three";
import { type Assets, EMPTY_ASSETS } from "../src/lib/mj-assets";
import { applyState, buildModel, frameBox, mjQuatToThree, type SimMeta } from "../src/lib/mj-scene";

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
  hfield: -1,
  tex: -1,
  texrepeat: [1, 1],
  texuniform: false,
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
  const model = buildModel(meta([geom({})]), EMPTY_ASSETS);
  applyState(model, { body_positions: [[0, 0, 0], [1, 0.5, 2]], body_orientations: [IDENT, IDENT] });
  model.root.updateWorldMatrix(true, true);
  close(model.bodies[1].getWorldPosition(new THREE.Vector3()), [1, 2, -0.5]);
});

test("an upright capsule stands along the screen's vertical axis", () => {
  const model = buildModel(meta([geom({ type: "capsule", size: [0.05, 0.3, 0] })]), EMPTY_ASSETS);
  applyState(model, { body_positions: [[0, 0, 0], [0, 0, 0]], body_orientations: [IDENT, IDENT] });
  close(worldBox(model.root), [0.1, 0.7, 0.1]);
});

test("a body rotated 90 degrees about MuJoCo's y axis lays its capsule along x", () => {
  const model = buildModel(meta([geom({ type: "capsule", size: [0.05, 0.3, 0] })]), EMPTY_ASSETS);
  const q = [Math.SQRT1_2, 0, Math.SQRT1_2, 0]; // w x y z
  applyState(model, { body_positions: [[0, 0, 0], [0, 0, 0]], body_orientations: [IDENT, q] });
  close(worldBox(model.root), [0.7, 0.1, 0.1]);
});

test("box and cylinder sizes are MuJoCo half-extents", () => {
  const box = buildModel(meta([geom({ type: "box", size: [0.1, 0.2, 0.3] })]), EMPTY_ASSETS);
  close(worldBox(box.root), [0.2, 0.6, 0.4]);
  const cyl = buildModel(meta([geom({ type: "cylinder", size: [0.1, 0.25, 0] })]), EMPTY_ASSETS);
  close(worldBox(cyl.root), [0.2, 0.5, 0.2]);
});

test("a geom keeps its offset inside the body frame and its colour", () => {
  const model = buildModel(meta([geom({ pos: [0, 0, 0.5], rgba: [0.2, 0.4, 0.8, 1] })]), EMPTY_ASSETS);
  model.root.updateWorldMatrix(true, true);
  const mesh = model.bodies[1].children[0] as THREE.Mesh;
  close(mesh.getWorldPosition(new THREE.Vector3()), [0, 0.5, 0]);
  const c = (mesh.material as THREE.MeshStandardMaterial).color;
  expect(c.getHexString()).toBe(new THREE.Color().setRGB(0.2, 0.4, 0.8).getHexString());
});

const withAssets = (over: Partial<Assets>): Assets => ({ ...EMPTY_ASSETS, ...over });
const tet = {
  vert: new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 2]),
  face: new Uint16Array([0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]),
  uv: null,
};
const checker = { width: 2, height: 2, nchannel: 3, data: new Uint8Array(12).fill(200) };
const firstMesh = (model: ReturnType<typeof buildModel>, body = 1) => model.bodies[body].children[0] as THREE.Mesh;

test("a mesh geom is built from the job's vertices and faces", () => {
  const model = buildModel(meta([geom({ type: "mesh", mesh: 3 })]), withAssets({ meshes: { "3": tet } }));
  close(worldBox(model.root), [1, 2, 1]);
});

test("a mesh whose asset is missing is skipped, not drawn as something else", () => {
  const model = buildModel(meta([geom({ type: "mesh", mesh: 9 })]), EMPTY_ASSETS);
  expect(model.bodies[1].children.length).toBe(0);
});

test("a height field spans its footprint and rises to its top elevation", () => {
  // 2 rows x 3 columns, heights 0..1 of 0.5 m, on a 6 m x 4 m footprint; row 0 is at -y.
  const hills = { nrow: 2, ncol: 3, size: [3, 2, 0.5, 0.1], data: new Float32Array([0, 0, 0, 1, 1, 1]) };
  const model = buildModel(meta([geom({ type: "hfield", hfield: 0, body: 0 })]), withAssets({ hfields: { "0": hills } }));
  close(worldBox(model.root), [6, 0.5, 4]);
  const pos = firstMesh(model, 0).geometry.getAttribute("position");
  const high = [0, 1, 2, 3, 4, 5].filter((i) => pos.getZ(i) > 0.4).map((i) => pos.getY(i));
  expect(high).toEqual([2, 2, 2]); // the raised row is the +y edge in MuJoCo's frame
});

test("a plane with a uniform checker material repeats it per metre", () => {
  const floor = geom({ type: "plane", body: 0, size: [2, 3, 0.1], tex: 0, texrepeat: [5, 5], texuniform: true });
  const model = buildModel(meta([floor]), withAssets({ textures: { "0": checker } }));
  const map = (firstMesh(model, 0).material as THREE.MeshStandardMaterial).map as THREE.DataTexture;
  expect([map.image.width, map.image.height]).toEqual([2, 2]);
  expect(map.image.data?.length).toBe(16); // RGB expanded to RGBA
  expect([map.repeat.x, map.repeat.y]).toEqual([20, 30]);
  expect(map.wrapS).toBe(THREE.RepeatWrapping);
});

test("the material colour modulates its texture, as in MuJoCo", () => {
  const floor = geom({ type: "plane", body: 0, tex: 0, rgba: [0.2, 0.4, 0.8, 1] });
  const model = buildModel(meta([floor]), withAssets({ textures: { "0": checker } }));
  const material = firstMesh(model, 0).material as THREE.MeshStandardMaterial;
  expect(material.color.getHexString()).toBe(new THREE.Color().setRGB(0.2, 0.4, 0.8).getHexString());
  expect(material.map).not.toBeNull();
});

test("a textured box stays flat-coloured: its texture mapping is not MuJoCo's", () => {
  const box = geom({ type: "box", size: [1, 1, 1], tex: 0 });
  const model = buildModel(meta([box]), withAssets({ textures: { "0": checker } }));
  expect((firstMesh(model).material as THREE.MeshStandardMaterial).map).toBeNull();
});

test("a textured mesh carries its texture coordinates", () => {
  const tri = { vert: new Float32Array([0, 0, 0, 4, 0, 0, 0, 2, 0]), face: null, uv: new Float32Array([0, 0, 1, 0, 0.5, 1]) };
  const model = buildModel(
    meta([geom({ type: "mesh", mesh: 1, tex: 0 })]),
    withAssets({ meshes: { "1": tri }, textures: { "0": checker } }),
  );
  const mesh = firstMesh(model);
  expect(mesh.geometry.getAttribute("uv").count).toBe(3);
  expect(mesh.geometry.index).toBeNull();
  expect((mesh.material as THREE.MeshStandardMaterial).map).not.toBeNull();
});

test("a job without geom data still shows one marker per body", () => {
  const model = buildModel({ ...meta([]), geoms: undefined }, EMPTY_ASSETS);
  expect(model.bodies[1].children.length).toBe(1);
});

// --- what the camera frames -------------------------------------------------------------------

const place = (model: ReturnType<typeof buildModel>, arm: number[]) =>
  applyState(model, { body_positions: [[0, 0, 0], arm], body_orientations: [IDENT, IDENT] });

test("the camera frames the bodies, not the floor under them", () => {
  const model = buildModel(meta([geom({ type: "plane", body: 0, size: [0, 0, 1] }), geom({})]), EMPTY_ASSETS);
  place(model, [0, 0, 1]);
  close(frameBox(model).getSize(new THREE.Vector3()), [0.2, 0.2, 0.2]);
});

test("a body that fell out of the world does not drag the camera after it", () => {
  // e.g. a ball that rolled off a terrain and is 6 km down
  const model = buildModel(meta([geom({ type: "box", body: 0, size: [1, 1, 1] }), geom({})]), EMPTY_ASSETS);
  place(model, [0, 0, -6830]);
  close(frameBox(model).getSize(new THREE.Vector3()), [2, 2, 2]);
});

test("static terrain is part of the frame", () => {
  const hills = { nrow: 2, ncol: 2, size: [3, 3, 0.5, 0.1], data: new Float32Array([0, 0, 1, 1]) };
  const model = buildModel(
    meta([geom({ type: "hfield", hfield: 0, body: 0 }), geom({})]),
    { ...EMPTY_ASSETS, hfields: { "0": hills } },
  );
  place(model, [0, 0, 1]);
  close(frameBox(model).getSize(new THREE.Vector3()), [6, 1.1, 6]);
});
