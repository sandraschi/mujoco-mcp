"""Binary viewer assets: meshes, height fields and textures in one compact file.

The first version shipped mesh vertices as JSON (16 MB for a Unitree Go2). The format here is
shared with web_sota/src/lib/mj-assets.ts; tests/fixtures/viewer_assets.bin pins it for both.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

mujoco = pytest.importorskip("mujoco")

from mujoco_mcp import _sim_runner as runner  # noqa: E402
from mujoco_mcp import viewer_assets as va  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "viewer_assets.bin"

SCENE = """<mujoco>
  <asset>
    <texture name="grid" type="2d" builtin="checker" rgb1="0.1 0.2 0.3" rgb2="0.9 0.8 0.7" width="64" height="64"/>
    <material name="floor" texture="grid" texrepeat="5 5" texuniform="true"/>
    <mesh name="tet" vertex="0 0 0  1 0 0  0 1 0  0 0 2"/>
    <hfield name="hills" nrow="3" ncol="4" size="2 1 0.5 0.1"/>
  </asset>
  <worldbody>
    <geom name="floor" type="plane" size="0 0 0.05" material="floor"/>
    <geom name="terrain" type="hfield" hfield="hills" pos="5 0 0"/>
    <body name="b" pos="0 0 1"><joint type="free"/>
      <geom name="tet" type="mesh" mesh="tet" rgba="1 0 0 1"/>
      <geom name="hull" type="mesh" mesh="tet" group="3"/>
    </body>
  </worldbody>
</mujoco>"""


@pytest.fixture
def model():
    m = mujoco.MjModel.from_xml_string(SCENE)
    m.hfield_data[:] = np.linspace(0, 1, 12)
    return m


def test_geoms_name_the_assets_they_need(model):
    specs = {g["name"]: g for g in runner.geom_specs(model)}

    assert specs["floor"]["tex"] == 0
    assert specs["floor"]["texrepeat"] == [5.0, 5.0] and specs["floor"]["texuniform"] is True
    assert specs["terrain"]["type"] == "hfield" and specs["terrain"]["hfield"] == 0
    assert specs["tet"]["mesh"] == 0 and specs["tet"]["tex"] == -1


def test_mesh_round_trips_within_quantisation_error(model):
    assets = va.decode(va.encode(model, runner.geom_specs(model)))
    mesh = assets["meshes"]["0"]

    assert mesh["face"].shape == (4, 3)
    # MuJoCo recentres and realigns a mesh on load; the model's vertices are the reference.
    np.testing.assert_allclose(mesh["vert"], model.mesh_vert[:4], atol=1e-4)
    np.testing.assert_array_equal(mesh["face"], model.mesh_face[:4])


def test_height_field_keeps_its_grid_and_size(model):
    hfield = va.decode(va.encode(model, runner.geom_specs(model)))["hfields"]["0"]

    assert (hfield["nrow"], hfield["ncol"]) == (3, 4)
    assert hfield["size"] == pytest.approx([2, 1, 0.5, 0.1])
    np.testing.assert_allclose(hfield["data"].ravel(), np.linspace(0, 1, 12), atol=1e-4)


def test_texture_pixels_are_carried(model):
    tex = va.decode(va.encode(model, runner.geom_specs(model)))["textures"]["0"]

    assert (tex["width"], tex["height"], tex["nchannel"]) == (64, 64, 3)
    colours = {tuple(c) for c in tex["data"].reshape(-1, 3)[:: 64 * 16 + 3].tolist()}
    assert colours <= {(26, 51, 76), (230, 204, 178), (25, 51, 76), (229, 204, 178)}


def test_large_textures_are_downsampled():
    big = SCENE.replace('width="64" height="64"', 'width="2048" height="1024"')
    m = mujoco.MjModel.from_xml_string(big)

    tex = va.decode(va.encode(m, runner.geom_specs(m)))["textures"]["0"]

    assert (tex["width"], tex["height"]) == (512, 256)


def test_only_assets_of_visible_geoms_are_included(model):
    visible = [g for g in runner.geom_specs(model) if g["name"] != "terrain"]

    assert va.decode(va.encode(model, visible))["hfields"] == {}


def test_model_without_assets_encodes_to_nothing():
    m = mujoco.MjModel.from_xml_string(
        '<mujoco><worldbody><geom type="sphere" size="1"/></worldbody></mujoco>'
    )
    assert va.encode(m, runner.geom_specs(m)) == b""


def test_binary_is_much_smaller_than_json(model):
    blob = va.encode(model, runner.geom_specs(model))
    as_json = json.dumps({"vert": model.mesh_vert.ravel().tolist(), "tex": model.tex_data.tolist()})
    assert len(blob) < len(as_json) / 2


def fixture_model() -> SimpleNamespace:
    """Hand-written arrays (no MuJoCo compile), so the bytes are the same on every platform.

    Mesh 0: a plain tetrahedron. Mesh 1: one textured triangle. A 2x3 height field. A 2x2 RGB
    texture. web_sota/tests/mj-assets.test.ts asserts these same values after decoding.
    """
    return SimpleNamespace(
        mesh_vertadr=np.array([0, 4]),
        mesh_vertnum=np.array([4, 3]),
        mesh_faceadr=np.array([0, 4]),
        mesh_facenum=np.array([4, 1]),
        mesh_vert=np.array(
            [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 2], [0, 0, 0], [4, 0, 0], [0, 2, 0]], float
        ),
        mesh_face=np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3], [0, 1, 2]]),
        mesh_texcoordadr=np.array([-1, 0]),
        mesh_texcoord=np.array([[0, 0], [1, 0], [0.5, 1]], float),
        mesh_facetexcoord=np.array([[0, 0, 0]] * 4 + [[0, 1, 2]]),
        hfield_nrow=np.array([2]),
        hfield_ncol=np.array([3]),
        hfield_adr=np.array([0]),
        hfield_size=np.array([[3.0, 2.0, 1.0, 0.5]]),
        hfield_data=np.array([0, 0.2, 0.4, 0.6, 0.8, 1.0]),
        tex_height=np.array([2]),
        tex_width=np.array([2]),
        tex_nchannel=np.array([3]),
        tex_adr=np.array([0]),
        tex_data=np.array([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255], dtype=np.uint8),
    )


FIXTURE_GEOMS = [
    {"mesh": 0, "hfield": -1, "tex": -1},
    {"mesh": 1, "hfield": -1, "tex": 0},
    {"mesh": -1, "hfield": 0, "tex": -1},
]


def test_format_matches_the_fixture_the_web_decoder_is_tested_against():
    assert va.encode(fixture_model(), FIXTURE_GEOMS) == FIXTURE.read_bytes()


def test_textured_mesh_gets_a_vertex_per_position_and_texture_coordinate_pair():
    mesh = va.decode(va.encode(fixture_model(), FIXTURE_GEOMS))["meshes"]["1"]

    assert mesh["face"].tolist() == [[0, 1, 2]]
    np.testing.assert_allclose(mesh["vert"], [[0, 0, 0], [4, 0, 0], [0, 2, 0]], atol=1e-4)
    np.testing.assert_allclose(mesh["uv"], [[0, 0], [1, 0], [0.5, 1]])


def test_runner_writes_the_assets_file(tmp_path):
    path = tmp_path / "scene.xml"
    path.write_text(SCENE)
    subprocess.run(
        [sys.executable, runner.__file__, "--model-path", str(path), "--job-id", "a1"]
        + ["--jobs-dir", str(tmp_path), "--duration", "0.01", "--speed", "0"],
        check=True,
        timeout=60,
    )

    meta = json.loads((tmp_path / "a1" / "metadata.json").read_text())
    assert meta["has_assets"] is True
    assert set(va.decode((tmp_path / "a1" / "assets.bin").read_bytes())) == {
        "meshes",
        "hfields",
        "textures",
    }


def test_textured_mesh_shares_vertices_between_triangles_where_it_can():
    # Two triangles sharing an edge, with matching texture coordinates along it: 4 vertices,
    # not 6. A seam (same position, different coordinate) would split the vertex.
    model = fixture_model()
    model.mesh_vertnum = np.array([4, 4])
    model.mesh_facenum = np.array([4, 2])
    model.mesh_vert = np.vstack([model.mesh_vert[:4], [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]])
    model.mesh_face = np.vstack([model.mesh_face[:4], [[0, 1, 2], [0, 2, 3]]])
    model.mesh_texcoord = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float)
    model.mesh_facetexcoord = np.vstack([model.mesh_facetexcoord[:4], [[0, 1, 2], [0, 2, 3]]])

    mesh = va.decode(va.encode(model, FIXTURE_GEOMS))["meshes"]["1"]

    assert len(mesh["vert"]) == 4 and mesh["face"].shape == (2, 3)
    corners = mesh["vert"][mesh["face"]].reshape(-1, 3)
    np.testing.assert_allclose(
        corners, [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 0, 0], [1, 1, 0], [0, 1, 0]], atol=1e-4
    )
    np.testing.assert_allclose(mesh["uv"][mesh["face"]].reshape(-1, 2), corners[:, :2], atol=1e-6)
