"""Models that span several files (includes, meshes) must reach the depot whole and compiled.

Before 2026-12-20 only the top-level XML was copied to ``models/<name>.xml``: every Menagerie
robot was registered and then crashed at start_sim, and a scene saved under the name of the file
it includes ("go2.xml") included itself.
"""

from __future__ import annotations

from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")

from mujoco_mcp.model_fetch import ModelFetchError, fetch_model, safe_model_name  # noqa: E402

SCENE = """<mujoco model="scene">
  <include file="robot.xml"/>
  <worldbody><geom name="floor" type="plane" size="1 1 0.1"/></worldbody>
</mujoco>
"""
ROBOT = """<mujoco model="robot">
  <compiler meshdir="assets"/>
  <asset><mesh name="tet" file="tet.obj"/></asset>
  <worldbody>
    <body name="base" pos="0 0 0.5">
      <joint name="hinge" type="hinge" axis="0 1 0"/>
      <geom type="mesh" mesh="tet" mass="1"/>
    </body>
  </worldbody>
  <actuator><motor name="m" joint="hinge"/></actuator>
</mujoco>
"""
TET = "v 0 0 0\nv 0.1 0 0\nv 0 0.1 0\nv 0 0 0.1\nf 1 3 2\nf 1 2 4\nf 1 4 3\nf 2 3 4\n"

BASE = "https://example.invalid/menagerie/robot"
REMOTE = {
    f"{BASE}/scene.xml": SCENE.encode(),
    f"{BASE}/robot.xml": ROBOT.encode(),
    f"{BASE}/assets/tet.obj": TET.encode(),
}


def _remote(files: dict[str, bytes]):
    def get(url: str) -> bytes:
        if url not in files:
            raise OSError(f"404 {url}")
        return files[url]

    return get


@pytest.fixture
def source_tree(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    (src / "assets").mkdir(parents=True)
    (src / "scene.xml").write_text(SCENE)
    (src / "robot.xml").write_text(ROBOT)
    (src / "assets" / "tet.obj").write_text(TET)
    return src


def test_local_model_is_copied_with_its_includes_and_meshes(source_tree, tmp_path):
    depot = tmp_path / "models"
    result = fetch_model(str(source_tree / "scene.xml"), "bot", depot)

    assert Path(result["path"]) == (depot / "bot" / "scene.xml").resolve()
    assert (depot / "bot" / "robot.xml").exists()
    assert (depot / "bot" / "assets" / "tet.obj").exists()
    assert mujoco.MjModel.from_xml_path(result["path"]).nmesh == 1
    assert result["validated"] is True


def test_remote_model_downloads_every_referenced_file(tmp_path):
    result = fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(REMOTE))

    assert sorted(result["files"]) == ["assets/tet.obj", "robot.xml", "scene.xml"]
    assert mujoco.MjModel.from_xml_path(result["path"]).njnt == 1


def test_depot_name_equal_to_an_included_file_does_not_self_include(tmp_path):
    result = fetch_model(f"{BASE}/scene.xml", "robot", tmp_path, http_get=_remote(REMOTE))

    assert mujoco.MjModel.from_xml_path(result["path"]).nu == 1


def test_metadata_counts_come_from_the_compiled_model(tmp_path):
    result = fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(REMOTE))

    # The joint, body and actuator all live in the included file, not in scene.xml.
    assert result["metadata"] == {"joint_count": 1, "body_count": 1, "actuator_count": 1}


def test_model_that_does_not_compile_is_rejected_and_leaves_nothing_behind(tmp_path):
    files = {k: v for k, v in REMOTE.items() if not k.endswith("tet.obj")}

    with pytest.raises(ModelFetchError):
        fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(files))

    assert not (tmp_path / "bot").exists()


def test_failed_reload_keeps_the_previous_working_model(tmp_path):
    fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(REMOTE))
    broken = {f"{BASE}/scene.xml": b"<mujoco><worldbody><nonsense/></worldbody></mujoco>"}

    with pytest.raises(ModelFetchError):
        fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(broken))

    assert mujoco.MjModel.from_xml_path(str(tmp_path / "bot" / "scene.xml")).njnt == 1


def test_reference_outside_the_model_folder_is_refused(tmp_path):
    files = {f"{BASE}/scene.xml": b'<mujoco><include file="../../secrets.xml"/></mujoco>'}

    with pytest.raises(ModelFetchError, match="outside"):
        fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(files))


@pytest.mark.parametrize("name", ["../evil", "a/b", "a\\b", "", ".hidden", "con:1", "x" * 81])
def test_unsafe_depot_names_are_refused(name):
    with pytest.raises(ModelFetchError):
        safe_model_name(name)


@pytest.mark.parametrize("name", ["h1", "unitree_go2", "franka-panda.v2"])
def test_ordinary_depot_names_are_accepted(name):
    assert safe_model_name(name) == name


def test_load_model_tool_reports_failure_instead_of_registering_a_broken_model(
    tmp_path, monkeypatch
):
    import mujoco_mcp.server as srv

    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)
    bad = tmp_path / "bad.xml"
    bad.write_text('<mujoco><include file="missing.xml"/></mujoco>')

    result = srv.load_model(uri=str(bad), name="bad")

    assert result["success"] is False
    assert "bad" not in srv._load_depot()


def test_load_model_tool_registers_a_multi_file_model(source_tree, tmp_path, monkeypatch):
    import mujoco_mcp.server as srv

    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)

    result = srv.load_model(uri=str(source_tree / "scene.xml"), name="bot")

    assert result["success"] is True
    assert result["joint_count"] == 1
    assert mujoco.MjModel.from_xml_path(srv._load_depot()["bot"]["path"]).nmesh == 1


def test_local_model_with_an_absolute_asset_folder_keeps_using_it(tmp_path):
    # e.g. a URDF/MJCF exported with <compiler meshdir="D:/robots/meshes"/>: the meshes stay
    # where they are and MuJoCo resolves them itself.
    meshes = tmp_path / "elsewhere"
    meshes.mkdir()
    (meshes / "tet.obj").write_text(TET)
    src = tmp_path / "abs.xml"
    src.write_text(ROBOT.replace('meshdir="assets"', f'meshdir="{meshes.as_posix()}"'))

    result = fetch_model(str(src), "absbot", tmp_path / "models")

    assert result["files"] == ["abs.xml"]
    assert mujoco.MjModel.from_xml_path(result["path"]).nmesh == 1


def test_remote_model_may_not_point_at_absolute_local_paths(tmp_path):
    files = {f"{BASE}/scene.xml": ROBOT.replace('meshdir="assets"', 'meshdir="/etc"').encode()}

    with pytest.raises(ModelFetchError, match="outside"):
        fetch_model(f"{BASE}/scene.xml", "bot", tmp_path, http_get=_remote(files))


URDF = """<robot name="ubot">
  <link name="base">
    <inertial><mass value="1"/><inertia ixx="0.01" iyy="0.01" izz="0.01" ixy="0" ixz="0" iyz="0"/></inertial>
    <collision><geometry><mesh filename="package://ubot_description/meshes/collision/tet.obj"/></geometry></collision>
  </link>
  <link name="arm">
    <inertial><mass value="1"/><inertia ixx="0.01" iyy="0.01" izz="0.01" ixy="0" ixz="0" iyz="0"/></inertial>
    <collision><geometry><mesh filename="meshes/collision/arm.obj"/></geometry></collision>
  </link>
  <joint name="shoulder" type="revolute">
    <parent link="base"/><child link="arm"/><axis xyz="0 1 0"/>
    <limit lower="-1" upper="1" effort="10" velocity="1"/>
  </joint>
</robot>
"""
URDF_BASE = "https://example.invalid/ubot_description"
URDF_REMOTE = {
    f"{URDF_BASE}/urdf/ubot.urdf": URDF.encode(),
    f"{URDF_BASE}/meshes/collision/tet.obj": TET.encode(),
    f"{URDF_BASE}/meshes/collision/arm.obj": TET.encode(),
}


def test_urdf_meshes_are_fetched_from_the_package_layout(tmp_path):
    # ROS layout: <pkg>/urdf/x.urdf referring to package://<pkg>/meshes/... and to paths
    # relative to the package root. MuJoCo looks for URDF meshes by base name beside the file.
    result = fetch_model(
        f"{URDF_BASE}/urdf/ubot.urdf", "ubot", tmp_path, http_get=_remote(URDF_REMOTE)
    )

    assert sorted(result["files"]) == ["arm.obj", "tet.obj", "ubot.urdf"]
    model = mujoco.MjModel.from_xml_path(result["path"])
    assert (model.nmesh, model.njnt) == (2, 1)


def test_local_urdf_with_meshes_beside_it_loads(tmp_path):
    src = tmp_path / "pkg"
    (src / "meshes" / "collision").mkdir(parents=True)
    (src / "ubot.urdf").write_text(URDF)
    (src / "meshes" / "collision" / "tet.obj").write_text(TET)
    (src / "meshes" / "collision" / "arm.obj").write_text(TET)

    result = fetch_model(str(src / "ubot.urdf"), "ubot", tmp_path / "models")

    assert mujoco.MjModel.from_xml_path(result["path"]).nmesh == 2
