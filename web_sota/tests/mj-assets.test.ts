// The binary viewer-assets format is written by src/mujoco_mcp/viewer_assets.py. The fixture is
// the one tests/test_viewer_assets.py pins the encoder to (see fixture_model there).
import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { decodeAssets, EMPTY_ASSETS } from "../src/lib/mj-assets";

const bytes = readFileSync(join(import.meta.dir, "../../tests/fixtures/viewer_assets.bin"));
const fixture = () => decodeAssets(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength));
const near = (got: ArrayLike<number>, want: number[], digits = 4) => {
  expect(got.length).toBe(want.length);
  want.forEach((w, i) => expect(got[i]).toBeCloseTo(w, digits));
};

test("indexed mesh: vertices are dequantised and faces kept", () => {
  const mesh = fixture().meshes["0"];
  near(mesh.vert, [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 2]);
  expect(Array.from(mesh.face ?? [])).toEqual([0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3]);
  expect(mesh.uv).toBeNull();
});

test("textured mesh: indexed vertices that each carry a texture coordinate", () => {
  const mesh = fixture().meshes["1"];
  expect(Array.from(mesh.face ?? [])).toEqual([0, 1, 2]);
  near(mesh.vert, [0, 0, 0, 4, 0, 0, 0, 2, 0]);
  near(mesh.uv ?? [], [0, 0, 1, 0, 0.5, 1]);
});

test("height field: grid, size and heights as fractions of the top", () => {
  const h = fixture().hfields["0"];
  expect([h.nrow, h.ncol]).toEqual([2, 3]);
  expect(h.size).toEqual([3, 2, 1, 0.5]);
  near(h.data, [0, 0.2, 0.4, 0.6, 0.8, 1]);
});

test("texture: raw pixels with their dimensions", () => {
  const t = fixture().textures["0"];
  expect([t.width, t.height, t.nchannel]).toEqual([2, 2, 3]);
  expect(Array.from(t.data)).toEqual([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255]);
});

test("an empty body means no assets", () => {
  expect(decodeAssets(new ArrayBuffer(0))).toEqual(EMPTY_ASSETS);
});

test("anything that is not an assets file is refused", () => {
  expect(() => decodeAssets(new TextEncoder().encode("<html>404</html>").buffer as ArrayBuffer)).toThrow();
});
