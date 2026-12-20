"""Compact binary file of what the web viewer cannot draw from numbers alone.

Layout (little endian), decoded by web_sota/src/lib/mj-assets.ts:

    b"MJA1" | u32 header length | header JSON, space-padded to 4 bytes | data

Every [offset, count] in the header is relative to the start of the data section, and every
block is padded to 4 bytes.

- meshes[id]: ``vert`` u16 x3 per vertex, real value = vmin + q * vscale;
  ``face`` u16 or u32 x3 per triangle (``[offset, triangles, bytes per index]``; null means
  the vertices are one per triangle corner); ``uv`` f32 x2 per vertex, or null.
- hfields[id]: ``data`` u16 per cell, row-major from -y, height = q / 65535 (of size[2]).
- textures[id]: ``data`` u8, ``nchannel`` per pixel, row-major. Longest side at most 512.
"""

from __future__ import annotations

import json
import struct

import numpy as np

MAGIC = b"MJA1"
MAX_TEXTURE_SIDE = 512
_TEXTURE_2D = 0


class _Blob:
    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.size = 0

    def add(self, array: np.ndarray) -> int:
        data = np.ascontiguousarray(array).tobytes()
        offset = self.size
        pad = (-len(data)) % 4
        self.parts.append(data + b"\0" * pad)
        self.size += len(data) + pad
        return offset


def _mesh(model, mesh_id: int, with_uv: bool, blob: _Blob) -> dict:
    v0, nv = int(model.mesh_vertadr[mesh_id]), int(model.mesh_vertnum[mesh_id])
    f0, nf = int(model.mesh_faceadr[mesh_id]), int(model.mesh_facenum[mesh_id])
    vert = np.asarray(model.mesh_vert[v0 : v0 + nv], dtype=np.float64)
    face = np.asarray(model.mesh_face[f0 : f0 + nf], dtype=np.int64)
    uv = None
    t0 = int(model.mesh_texcoordadr[mesh_id])
    if with_uv and t0 >= 0:
        # Texture coordinates have their own index per triangle corner. Make one vertex per
        # distinct (position, coordinate) pair: shared where both match, split along seams.
        corners = np.asarray(model.mesh_facetexcoord[f0 : f0 + nf], dtype=np.int64).ravel()
        pairs, index = np.unique(
            np.stack([face.ravel(), corners], axis=1), axis=0, return_inverse=True
        )
        uv = np.asarray(model.mesh_texcoord[t0 + pairs[:, 1]], dtype="<f4")
        vert = vert[pairs[:, 0]]
        face = np.asarray(index).reshape(-1, 3)

    vmin = vert.min(axis=0)
    span = vert.max(axis=0) - vmin
    span[span == 0] = 1.0
    quantised = np.round((vert - vmin) / span * 65535).astype("<u2")
    entry = {
        "vert": [blob.add(quantised), len(vert)],
        "vmin": vmin.tolist(),
        "vscale": (span / 65535).tolist(),
        "face": None,
        "uv": None,
    }
    if face is not None:
        width = 2 if len(vert) <= 65536 else 4
        entry["face"] = [blob.add(face.astype(f"<u{width}")), len(face), width]
    if uv is not None:
        entry["uv"] = [blob.add(uv), len(uv)]
    return entry


def _hfield(model, hfield_id: int, blob: _Blob) -> dict:
    nrow, ncol = int(model.hfield_nrow[hfield_id]), int(model.hfield_ncol[hfield_id])
    start = int(model.hfield_adr[hfield_id])
    data = np.clip(model.hfield_data[start : start + nrow * ncol], 0.0, 1.0)
    return {
        "nrow": nrow,
        "ncol": ncol,
        "size": np.asarray(model.hfield_size[hfield_id], dtype=float).tolist(),
        "data": [blob.add(np.round(data * 65535).astype("<u2")), nrow * ncol],
    }


def _texture(model, tex_id: int, blob: _Blob) -> dict:
    height, width = int(model.tex_height[tex_id]), int(model.tex_width[tex_id])
    channels = int(model.tex_nchannel[tex_id])
    start = int(model.tex_adr[tex_id])
    pixels = np.asarray(model.tex_data[start : start + height * width * channels], dtype=np.uint8)
    pixels = pixels.reshape(height, width, channels)
    step = -(-max(height, width) // MAX_TEXTURE_SIDE)
    pixels = pixels[::step, ::step]
    return {
        "width": int(pixels.shape[1]),
        "height": int(pixels.shape[0]),
        "nchannel": channels,
        "data": [blob.add(pixels), int(pixels.size)],
    }


def encode(model, geoms: list[dict]) -> bytes:
    """Assets of the given geoms (see _sim_runner.geom_specs); b"" when there are none."""
    blob = _Blob()
    textured_meshes = {g["mesh"] for g in geoms if g.get("mesh", -1) >= 0 and g.get("tex", -1) >= 0}
    header = {
        "version": 1,
        "meshes": {
            str(i): _mesh(model, i, i in textured_meshes, blob)
            for i in sorted({g["mesh"] for g in geoms if g.get("mesh", -1) >= 0})
        },
        "hfields": {
            str(i): _hfield(model, i, blob)
            for i in sorted({g["hfield"] for g in geoms if g.get("hfield", -1) >= 0})
        },
        "textures": {
            str(i): _texture(model, i, blob)
            for i in sorted({g["tex"] for g in geoms if g.get("tex", -1) >= 0})
        },
    }
    if not (header["meshes"] or header["hfields"] or header["textures"]):
        return b""
    text = json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8")
    text += b" " * ((-len(text)) % 4)
    return MAGIC + struct.pack("<I", len(text)) + text + b"".join(blob.parts)


def texture_of(model, geom_id: int) -> int:
    """Id of the 2D colour texture a geom's material uses, or -1."""
    import mujoco

    mat = int(model.geom_matid[geom_id])
    if mat < 0:
        return -1
    roles = np.atleast_1d(model.mat_texid[mat])
    tex = -1
    for role in (mujoco.mjtTextureRole.mjTEXROLE_RGB, mujoco.mjtTextureRole.mjTEXROLE_RGBA):
        if int(role) < len(roles) and int(roles[int(role)]) >= 0:
            tex = int(roles[int(role)])
            break
    if tex < 0 or int(model.tex_type[tex]) != _TEXTURE_2D:
        return -1
    return tex


def decode(data: bytes) -> dict:
    """Inverse of encode, with real-valued arrays. Used by tests and tools."""
    if not data:
        return {"meshes": {}, "hfields": {}, "textures": {}}
    if data[:4] != MAGIC:
        raise ValueError("Not a viewer assets file")
    (length,) = struct.unpack_from("<I", data, 4)
    header = json.loads(data[8 : 8 + length])
    base = 8 + length

    def take(offset: int, count: int, dtype: str) -> np.ndarray:
        return np.frombuffer(data, dtype=dtype, count=count, offset=base + offset)

    meshes = {}
    for key, m in header["meshes"].items():
        quantised = take(m["vert"][0], m["vert"][1] * 3, "<u2").reshape(-1, 3)
        meshes[key] = {
            "vert": np.array(m["vmin"]) + quantised * np.array(m["vscale"]),
            "face": take(m["face"][0], m["face"][1] * 3, f"<u{m['face'][2]}").reshape(-1, 3)
            if m["face"]
            else None,
            "uv": take(m["uv"][0], m["uv"][1] * 2, "<f4").reshape(-1, 2) if m["uv"] else None,
        }
    hfields = {
        key: {
            **{k: h[k] for k in ("nrow", "ncol", "size")},
            "data": take(*h["data"], "<u2").reshape(h["nrow"], h["ncol"]) / 65535,
        }
        for key, h in header["hfields"].items()
    }
    textures = {
        key: {
            **{k: t[k] for k in ("width", "height", "nchannel")},
            "data": take(*t["data"], "u1").reshape(t["height"], t["width"], t["nchannel"]),
        }
        for key, t in header["textures"].items()
    }
    return {"meshes": meshes, "hfields": hfields, "textures": textures}
