// Builds the Three.js scene graph for a MuJoCo model. No WebGL here, so it runs under bun test.
//
// Frames: MuJoCo is Z-up and writes quaternions as (w, x, y, z); Three.js is Y-up and wants
// (x, y, z, w). Everything MuJoCo lives under one root group rotated -90 degrees about X, so
// positions and geometry stay in MuJoCo coordinates and only quaternions are reordered.
import * as THREE from "three";
import type { Assets, TextureAsset } from "./mj-assets";

export interface GeomSpec {
  name: string;
  type: string; // plane | hfield | sphere | capsule | ellipsoid | cylinder | box | mesh | ...
  body: number;
  size: number[];
  pos: number[];
  quat: number[]; // w x y z
  rgba: number[];
  mesh: number; // ids into the job's assets, -1 when unused
  hfield?: number;
  tex?: number;
  texrepeat?: number[];
  texuniform?: boolean;
}

export interface SimMeta {
  body_names: string[];
  body_parents: number[];
  joint_names: string[];
  actuator_names: string[];
  geoms?: GeomSpec[];
  has_assets?: boolean;
}

export interface SimState {
  time?: number;
  step?: number;
  body_positions: number[][];
  body_orientations: number[][];
  qpos?: number[];
}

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

function geometryFor(g: GeomSpec, assets: Assets): THREE.BufferGeometry | null {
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
      const data = assets.meshes[String(g.mesh)];
      if (!data) return null;
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.BufferAttribute(data.vert, 3));
      if (data.face) geo.setIndex(new THREE.BufferAttribute(data.face, 1));
      if (data.uv) geo.setAttribute("uv", new THREE.BufferAttribute(data.uv, 2));
      geo.computeVertexNormals();
      return geo;
    }
    case "hfield": {
      const h = assets.hfields[String(g.hfield)];
      if (!h) return null;
      // PlaneGeometry lists its rows from +y down; MuJoCo's height data starts at -y.
      const geo = new THREE.PlaneGeometry(2 * h.size[0], 2 * h.size[1], h.ncol - 1, h.nrow - 1);
      const pos = geo.getAttribute("position");
      for (let i = 0; i < pos.count; i++) {
        const row = h.nrow - 1 - Math.floor(i / h.ncol);
        pos.setZ(i, h.data[row * h.ncol + (i % h.ncol)] * h.size[2]);
      }
      geo.computeVertexNormals();
      return geo;
    }
    default:
      return null; // sdf, flex: not drawn
  }
}

function textureFor(g: GeomSpec, tex: TextureAsset): THREE.DataTexture {
  // Three has no 3-channel format: expand to RGBA.
  const pixels = tex.width * tex.height;
  const rgba = new Uint8Array(pixels * 4);
  for (let i = 0; i < pixels; i++) {
    for (let c = 0; c < 3; c++) rgba[i * 4 + c] = tex.data[i * tex.nchannel + Math.min(c, tex.nchannel - 1)];
    rgba[i * 4 + 3] = tex.nchannel === 4 ? tex.data[i * 4 + 3] : 255;
  }
  const map = new THREE.DataTexture(rgba, tex.width, tex.height, THREE.RGBAFormat);
  map.colorSpace = THREE.SRGBColorSpace;
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.magFilter = THREE.LinearFilter;
  map.minFilter = THREE.LinearMipmapLinearFilter;
  map.generateMipmaps = true;
  const [rx, ry] = g.texrepeat ?? [1, 1];
  if (g.type === "plane" && g.texuniform) {
    // texuniform: the repeat count is per metre, not per geom.
    map.repeat.set(rx * 2 * (g.size[0] || INFINITE_PLANE), ry * 2 * (g.size[1] || INFINITE_PLANE));
  } else {
    map.repeat.set(rx, ry);
  }
  map.needsUpdate = true;
  return map;
}

// Three's own texture coordinates only match MuJoCo's on planes and on meshes that bring theirs.
const TEXTURABLE = new Set(["plane", "mesh"]);

export function buildModel(meta: SimMeta, assets: Assets): MjModelView {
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
    const geometry = geometryFor(g, assets);
    if (!body || !geometry) continue;
    const [r, gr, bl, alpha] = g.rgba;
    const tex = assets.textures[String(g.tex ?? -1)];
    const textured = tex && TEXTURABLE.has(g.type) && (g.type === "plane" || geometry.hasAttribute("uv"));
    const material = new THREE.MeshStandardMaterial({
      // As in MuJoCo, the material colour modulates the texture.
      color: new THREE.Color().setRGB(r, gr, bl),
      map: textured ? textureFor(g, tex) : null,
      transparent: alpha < 1,
      opacity: alpha,
      metalness: 0.1,
      roughness: 0.7,
      side: ["plane", "mesh", "hfield"].includes(g.type) ? THREE.DoubleSide : THREE.FrontSide,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.name = g.name;
    mesh.userData.geomType = g.type;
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

// Bodies further than this from the origin have left the scene (fell off the world, blew up).
const FRAME_LIMIT = 100;

// The region worth pointing the camera at: every drawn thing except infinite-looking floors and
// bodies that have left the scene. Empty when there is nothing to frame.
export function frameBox(model: MjModelView): THREE.Box3 {
  model.root.updateWorldMatrix(true, true);
  const box = new THREE.Box3();
  model.bodies.forEach((body, i) => {
    if (i > 0 && body.position.length() > FRAME_LIMIT) return;
    for (const child of body.children) {
      if (child.userData.geomType === "plane") continue;
      box.expandByObject(child);
    }
  });
  return box;
}

export function disposeModel(model: MjModelView) {
  model.root.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (mesh.isMesh) {
      mesh.geometry.dispose();
      const material = mesh.material as THREE.MeshStandardMaterial;
      material.map?.dispose();
      material.dispose();
    }
  });
  model.root.removeFromParent();
}
