// Decoder for the binary viewer-assets file written by src/mujoco_mcp/viewer_assets.py:
//
//   "MJA1" | u32 header length | header JSON (space padded to 4 bytes) | data
//
// Offsets in the header are relative to the data section. Little endian throughout.

export interface MeshAsset {
  vert: Float32Array; // x y z per vertex, MuJoCo mesh frame
  face: Uint16Array | Uint32Array | null; // null: vertices are already one per triangle corner
  uv: Float32Array | null;
}

export interface HFieldAsset {
  nrow: number;
  ncol: number;
  size: number[]; // half x, half y, top elevation, base thickness
  data: Float32Array; // 0..1 of the top elevation, row-major, row 0 at -y
}

export interface TextureAsset {
  width: number;
  height: number;
  nchannel: number;
  data: Uint8Array;
}

export interface Assets {
  meshes: Record<string, MeshAsset>;
  hfields: Record<string, HFieldAsset>;
  textures: Record<string, TextureAsset>;
}

export const EMPTY_ASSETS: Assets = { meshes: {}, hfields: {}, textures: {} };

export function decodeAssets(buffer: ArrayBuffer): Assets {
  if (buffer.byteLength === 0) return { meshes: {}, hfields: {}, textures: {} };
  const view = new DataView(buffer);
  const magic = String.fromCharCode(...new Uint8Array(buffer, 0, Math.min(4, buffer.byteLength)));
  if (magic !== "MJA1") throw new Error("Not a viewer assets file");
  const headerLength = view.getUint32(4, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 8, headerLength)));
  const base = 8 + headerLength;

  const meshes: Assets["meshes"] = {};
  for (const [id, m] of Object.entries<any>(header.meshes ?? {})) {
    const [vertOffset, vertCount] = m.vert;
    const quantised = new Uint16Array(buffer, base + vertOffset, vertCount * 3);
    const vert = new Float32Array(vertCount * 3);
    for (let i = 0; i < vert.length; i++) vert[i] = m.vmin[i % 3] + quantised[i] * m.vscale[i % 3];
    let face: MeshAsset["face"] = null;
    if (m.face) {
      const [offset, count, width] = m.face;
      face =
        width === 2
          ? new Uint16Array(buffer, base + offset, count * 3)
          : new Uint32Array(buffer, base + offset, count * 3);
    }
    const uv = m.uv ? new Float32Array(buffer, base + m.uv[0], m.uv[1] * 2) : null;
    meshes[id] = { vert, face, uv };
  }

  const hfields: Assets["hfields"] = {};
  for (const [id, h] of Object.entries<any>(header.hfields ?? {})) {
    const quantised = new Uint16Array(buffer, base + h.data[0], h.data[1]);
    hfields[id] = { nrow: h.nrow, ncol: h.ncol, size: h.size, data: Float32Array.from(quantised, (q) => q / 65535) };
  }

  const textures: Assets["textures"] = {};
  for (const [id, t] of Object.entries<any>(header.textures ?? {})) {
    textures[id] = {
      width: t.width,
      height: t.height,
      nchannel: t.nchannel,
      data: new Uint8Array(buffer, base + t.data[0], t.data[1]),
    };
  }
  return { meshes, hfields, textures };
}
