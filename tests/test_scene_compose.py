"""Props and composed scenes: a base, plus props and depot robots dropped into it.

A sim is one compiled model, so "drop a box next to the robot" means building a new model.
Every test here compiles what was built, from the depot folder it was stored in.
"""

from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")
np = pytest.importorskip("numpy")

import mujoco_mcp.server as srv  # noqa: E402
from mujoco_mcp import scene_compose  # noqa: E402

TETRA = "v 0 0 0\nv 0.1 0 0\nv 0 0.1 0\nv 0 0 0.1\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 1 4 3\n"
PYRAMID = (
    "v 0 0 0\nv 0.2 0 0\nv 0.2 0.2 0\nv 0 0.2 0\nv 0.1 0.1 0.2\n"
    "f 1 4 3\nf 1 3 2\nf 1 2 5\nf 2 3 5\nf 3 4 5\nf 4 1 5\n"
)

# A robot the way Menagerie ships one: its own floor, light and sky, meshes in a subfolder.
ROBOT = """<mujoco model="{model}">
  <compiler meshdir="assets"/>
  <asset>
    <texture type="skybox" builtin="gradient" rgb1="0.3 0.5 0.7" rgb2="0 0 0" width="32" height="192"/>
    <mesh name="shell" file="shell.obj"/>
  </asset>
  <worldbody>
    <light pos="0 0 3"/>
    <geom name="floor" type="plane" size="0 0 0.05"/>
    <body name="link" pos="0 0 0.5">
      <joint name="hinge" type="hinge" axis="0 1 0"/>
      <geom type="mesh" mesh="shell" mass="1"/>
    </body>
  </worldbody>
  <actuator><motor name="motor" joint="hinge"/></actuator>
</mujoco>
"""


@pytest.fixture
def depot(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)
    return tmp_path


def _add_robot(tmp_path: Path, name: str, mesh: str = TETRA) -> None:
    src = tmp_path / "src" / name
    (src / "assets").mkdir(parents=True)
    (src / "assets" / "shell.obj").write_text(mesh)
    (src / "robot.xml").write_text(ROBOT.format(model=name))
    assert srv.load_model(str(src / "robot.xml"), name)["success"]


def _compiled(result: dict):
    assert result["success"], result.get("error")
    model = mujoco.MjModel.from_xml_path(result["path"])
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    return model, data


def _body(model, name: str) -> int:
    body = mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, name)
    assert body >= 0, f"no body named {name}"
    return body


def _geoms_of(model, body: int) -> list[int]:
    return [g for g in range(model.ngeom) if model.geom_bodyid[g] == body]


# --- the catalogue ----------------------------------------------------------------------------


def test_the_catalogue_lists_each_prop_with_its_parameters_and_defaults():
    props = srv.list_props()["props"]

    assert set(props) == {
        "box",
        "ball",
        "cylinder",
        "capsule",
        "ramp",
        "stairs",
        "table",
        "wall",
        "hurdle",
    }
    assert props["box"]["params"]["size"]["default"] == [0.2, 0.2, 0.2]
    assert props["stairs"]["params"]["steps"]["default"] == 5
    assert props["box"]["fixed"] is False
    assert props["stairs"]["fixed"] is True
    for prop in props.values():
        assert prop["description"]


@pytest.mark.parametrize("prop", sorted(scene_compose.PROPS))
def test_every_prop_builds_with_its_defaults_and_rests_on_the_floor(depot, prop):
    result = srv.compose_scene("scene", [{"prop": prop, "pos": [1, 2, 0]}])
    model, data = _compiled(result)

    for _ in range(1500):
        mujoco.mj_step(model, data)

    body = _body(model, f"{prop}1")
    assert np.all(np.isfinite(data.qpos))
    # Placed with its underside on the floor at (1, 2): it neither sinks nor flies off.
    assert abs(data.xpos[body][0] - 1) < 0.05 and abs(data.xpos[body][1] - 2) < 0.05
    assert -0.01 < data.xpos[body][2] < 0.01


# --- single props -----------------------------------------------------------------------------


def test_a_box_is_placed_with_its_underside_at_the_given_height(depot):
    item = {"prop": "box", "size": [0.4, 0.2, 0.6], "pos": [1, 0, 0.5]}
    model, data = _compiled(srv.compose_scene("scene", [item]))

    body = _body(model, "box1")
    (geom,) = _geoms_of(model, body)
    assert model.geom_size[geom].tolist() == pytest.approx([0.2, 0.1, 0.3])
    assert data.geom_xpos[geom].tolist() == pytest.approx([1, 0, 0.5 + 0.3])


def test_a_loose_prop_falls_and_a_fixed_one_does_not(depot):
    items = [
        {"prop": "box", "name": "loose", "pos": [0, 0, 1]},
        {"prop": "box", "name": "held", "pos": [1, 0, 1], "fixed": True},
    ]
    model, data = _compiled(srv.compose_scene("scene", items))

    for _ in range(1000):
        mujoco.mj_step(model, data)

    assert data.xpos[_body(model, "loose")][2] < 0.05
    assert data.xpos[_body(model, "held")][2] == pytest.approx(1)
    assert model.body_dofnum[_body(model, "held")] == 0


def test_mass_and_colour_are_applied(depot):
    item = {"prop": "ball", "radius": 0.1, "mass": 2.5, "rgba": [1, 0, 0, 1]}
    model, _ = _compiled(srv.compose_scene("scene", [item]))

    body = _body(model, "ball1")
    assert model.body_mass[body] == pytest.approx(2.5)
    assert model.geom_rgba[_geoms_of(model, body)[0]].tolist() == [1, 0, 0, 1]


def test_stairs_rise_one_step_at_a_time(depot):
    item = {"prop": "stairs", "steps": 4, "rise": 0.1, "run": 0.3, "width": 1.0}
    model, data = _compiled(srv.compose_scene("scene", [item]))

    geoms = _geoms_of(model, _body(model, "stairs1"))
    tops = sorted(float(data.geom_xpos[g][2] + model.geom_size[g][2]) for g in geoms)
    fronts = sorted(float(data.geom_xpos[g][0] - model.geom_size[g][0]) for g in geoms)
    assert tops == pytest.approx([0.1, 0.2, 0.3, 0.4])
    assert fronts == pytest.approx([0.0, 0.3, 0.6, 0.9])


def test_a_ramp_climbs_at_the_asked_angle_from_the_floor(depot):
    item = {"prop": "ramp", "length": 2.0, "width": 1.0, "angle": 20}
    model, data = _compiled(srv.compose_scene("scene", [item]))

    (geom,) = _geoms_of(model, _body(model, "ramp1"))
    along = data.geom_xmat[geom].reshape(3, 3)[:, 0]
    # The scene is stored as XML, which keeps about six significant digits.
    assert math.degrees(math.atan2(along[2], along[0])) == pytest.approx(20, abs=1e-3)
    # The upper surface starts at the floor at the prop's origin and ends 2 m up the slope.
    top = data.geom_xmat[geom].reshape(3, 3) @ np.array([0, 0, model.geom_size[geom][2]])
    low = data.geom_xpos[geom] + top - along * model.geom_size[geom][0]
    assert low.tolist() == pytest.approx([0, 0, 0], abs=1e-5)


def test_yaw_turns_a_prop_about_the_vertical(depot):
    item = {"prop": "wall", "length": 2.0, "yaw": 90}
    model, data = _compiled(srv.compose_scene("scene", [item]))

    (geom,) = _geoms_of(model, _body(model, "wall1"))
    assert data.geom_xmat[geom].reshape(3, 3)[:, 0].tolist() == pytest.approx([0, 1, 0], abs=1e-9)


def test_props_are_numbered_per_kind_unless_named(depot):
    items = [{"prop": "box"}, {"prop": "ball", "pos": [1, 0, 0]}, {"prop": "box", "pos": [2, 0, 0]}]
    result = srv.compose_scene("scene", items)

    assert [item["name"] for item in result["items"]] == ["box1", "ball1", "box2"]


# --- robots from the depot --------------------------------------------------------------------


def test_a_depot_robot_is_dropped_in_with_its_joints_actuators_and_meshes(depot):
    _add_robot(depot, "arm")

    result = srv.compose_scene("scene", [{"model": "arm", "name": "a", "pos": [2, 1, 0]}])
    model, data = _compiled(result)

    assert data.xpos[_body(model, "a_link")].tolist() == pytest.approx([2, 1, 0.5])
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_ACTUATOR, "a_motor") >= 0
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_JOINT, "a_hinge") >= 0
    assert model.nmesh == 1


def test_a_robot_brings_neither_a_second_floor_nor_its_lights_and_sky(depot):
    _add_robot(depot, "arm")

    model, _ = _compiled(srv.compose_scene("scene", [{"model": "arm"}]))

    planes = [g for g in range(model.ngeom) if model.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE]
    empty, _ = _compiled(srv.compose_scene("empty_scene", []))
    assert len(planes) == 1
    assert model.nlight == empty.nlight
    assert model.ntex == empty.ntex


def test_the_same_robot_can_be_dropped_in_twice(depot):
    _add_robot(depot, "arm")
    items = [{"model": "arm", "name": "a"}, {"model": "arm", "name": "b", "pos": [1, 0, 0]}]

    result = srv.compose_scene("scene", items)
    model, data = _compiled(result)

    assert data.xpos[_body(model, "b_link")][0] - data.xpos[_body(model, "a_link")][0] == 1
    assert model.nu == 2
    stored = [p for p in Path(result["path"]).parent.rglob("shell.obj")]
    assert len(stored) == 1


def test_two_robots_with_equally_named_but_different_mesh_files_keep_their_own(depot):
    _add_robot(depot, "arm", TETRA)
    _add_robot(depot, "leg", PYRAMID)

    model, _ = _compiled(
        srv.compose_scene("scene", [{"model": "arm"}, {"model": "leg", "pos": [1, 0, 0]}])
    )

    assert sorted(model.mesh_vertnum.tolist()) == [4, 5]


def test_a_depot_model_can_be_the_base_and_keeps_its_own_floor(depot):
    _add_robot(depot, "arm")
    _add_robot(depot, "leg", PYRAMID)
    items = [{"model": "leg", "pos": [1, 0, 0]}, {"prop": "box", "pos": [0, 1, 0]}]

    model, _ = _compiled(srv.compose_scene("scene", items, base="arm"))

    planes = [g for g in range(model.ngeom) if model.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE]
    assert len(planes) == 1
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "link") >= 0
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "leg1_link") >= 0
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "box1") >= 0


# --- physics options --------------------------------------------------------------------------

TUNED = '<option timestep="0.001" impratio="50" cone="elliptic"/>\n  <compiler meshdir="assets"/>'


def _add_tuned_robot(tmp_path: Path, name: str) -> None:
    src = tmp_path / "src" / name
    (src / "assets").mkdir(parents=True)
    (src / "assets" / "shell.obj").write_text(TETRA)
    xml = ROBOT.format(model=name).replace('<compiler meshdir="assets"/>', TUNED)
    (src / "robot.xml").write_text(xml)
    assert srv.load_model(str(src / "robot.xml"), name)["success"]


def test_an_empty_scene_takes_the_physics_options_of_its_first_robot(depot):
    _add_tuned_robot(depot, "tuned")
    _add_robot(depot, "arm")
    items = [
        {"prop": "box"},
        {"model": "tuned", "pos": [1, 0, 0]},
        {"model": "arm", "pos": [2, 0, 0]},
    ]

    result = srv.compose_scene("scene", items)
    model, _ = _compiled(result)

    assert model.opt.timestep == pytest.approx(0.001)
    assert model.opt.impratio == pytest.approx(50)
    assert model.opt.cone == mujoco.mjtCone.mjCONE_ELLIPTIC
    assert result["physics_from"] == "tuned1"


def test_a_robot_whose_options_are_not_the_scenes_is_named_with_the_differences(depot):
    _add_tuned_robot(depot, "tuned")
    _add_robot(depot, "arm")

    result = srv.compose_scene("scene", [{"model": "tuned", "name": "t"}], base="arm")
    model, _ = _compiled(result)

    assert model.opt.timestep == pytest.approx(0.002)
    assert result["physics_from"] == "arm"
    (note,) = result["notes"]
    assert "t (tuned)" in note
    for field in ("timestep", "impratio", "cone"):
        assert field in note


def test_robots_that_agree_with_the_scene_leave_no_notes(depot):
    _add_robot(depot, "arm")

    result = srv.compose_scene("scene", [{"model": "arm"}, {"model": "arm", "pos": [1, 0, 0]}])

    assert result["notes"] == []


def test_a_scene_of_props_alone_has_default_physics(depot):
    result = srv.compose_scene("scene", [{"prop": "box"}])

    assert result["physics_from"] == "defaults"


# --- the depot --------------------------------------------------------------------------------


def test_a_composed_scene_is_a_depot_model_that_stands_on_its_own(depot):
    _add_robot(depot, "arm")
    items = [{"model": "arm", "name": "a"}, {"prop": "stairs", "pos": [1, 0, 0]}]

    result = srv.compose_scene("playground", items)
    shutil.rmtree(depot / "src")
    shutil.rmtree(srv.MODEL_DIR / "arm")

    entry = srv.list_models()["models"]["playground"]
    assert entry["composition"] == {"base": "empty", "items": items}
    assert Path(entry["path"]).parent == srv.MODEL_DIR / "playground"
    _compiled(result)


def test_a_composed_scene_runs_as_a_simulation(depot, monkeypatch):
    monkeypatch.setattr(srv, "JOBS_DIR", depot / "jobs")
    monkeypatch.setattr(srv, "_job_states", {})
    monkeypatch.setattr(srv, "_jobs", {})
    srv.compose_scene("playground", [{"prop": "ball", "pos": [0, 0, 1]}])

    started = srv.start_sim("playground", speed=0)
    try:
        assert started["success"], started
        import time

        deadline = time.monotonic() + 20
        while srv.get_state(started["job_id"]).get("step", 0) < 50:
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        srv.stop_sim(started["job_id"])


def test_composing_under_an_existing_name_replaces_that_scene(depot):
    srv.compose_scene("scene", [{"prop": "box"}])

    model, _ = _compiled(srv.compose_scene("scene", [{"prop": "ball"}]))

    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "box1") == -1
    assert mujoco.mj_name2id(model, mujoco.mjtObj.mjOBJ_BODY, "ball1") >= 0


# --- refusals ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("items", "base", "says"),
    [
        ([{"prop": "sofa"}], "empty", "Unknown prop 'sofa'"),
        ([{"prop": "box", "colour": "red"}], "empty", "'colour'"),
        ([{"prop": "box", "size": [0.1, 0, 0.1]}], "empty", "size"),
        ([{"prop": "stairs", "steps": 0}], "empty", "steps"),
        ([{"prop": "box", "pos": [0, 0]}], "empty", "pos"),
        ([{"prop": "box", "name": "a"}, {"prop": "ball", "name": "a"}], "empty", "'a'"),
        ([{"prop": "box", "name": "no spaces"}], "empty", "name"),
        ([{"model": "ghost"}], "empty", "'ghost'"),
        ([{"prop": "box"}], "ghost", "'ghost'"),
        ([{"prop": "box", "model": "arm"}], "empty", "either"),
        ([{"pos": [0, 0, 0]}], "empty", "either"),
        (["box"], "empty", "item 1"),
    ],
)
def test_a_scene_that_cannot_be_built_is_refused_and_nothing_is_stored(depot, items, base, says):
    result = srv.compose_scene("scene", items, base=base)

    assert result["success"] is False
    assert says in result["error"]
    assert "scene" not in srv.list_models()["models"]
    assert not (srv.MODEL_DIR / "scene").exists()


def test_a_refusal_names_the_props_that_exist(depot):
    error = srv.compose_scene("scene", [{"prop": "sofa"}])["error"]

    for prop in scene_compose.PROPS:
        assert prop in error


def test_an_unnamed_robot_whose_depot_name_is_no_body_name_still_gets_a_name(depot):
    _add_robot(depot, "franka-panda.v2")
    _add_robot(depot, "2link")

    result = srv.compose_scene("scene", [{"model": "franka-panda.v2"}, {"model": "2link"}])
    model, _ = _compiled(result)

    assert [item["name"] for item in result["items"]] == ["franka_panda_v2_1", "m2link1"]
    assert _body(model, "franka_panda_v2_1_link") > 0


BLOCKS = """<mujoco model="blocks">
  <worldbody>
    <geom name="floor" type="plane" size="5 5 0.05"/>
    <body name="base" pos="1 0 0.1">
      <freejoint/>
      <geom type="box" size="0.2 0.1 0.1"/>
      <body name="mast" pos="0 0 0.5">
        <geom type="sphere" size="0.05"/>
      </body>
    </body>
  </worldbody>
</mujoco>
"""


def _add_xml(tmp_path: Path, name: str, xml: str) -> None:
    src = tmp_path / "src" / name
    src.mkdir(parents=True)
    (src / "robot.xml").write_text(xml)
    assert srv.load_model(str(src / "robot.xml"), name)["success"]


def _bounds(outline):
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    return [min(xs), max(xs), min(ys), max(ys)]


def test_a_models_footprint_is_the_outline_of_its_geoms_seen_from_above(depot):
    from mujoco_mcp import scene_compose

    _add_xml(depot, "blocks", BLOCKS)
    shape = scene_compose.footprint(Path(srv._load_depot()["blocks"]["path"]))

    # The box, where the file puts it; the floor does not count.
    assert _bounds(shape["outline"]) == pytest.approx([0.8, 1.2, -0.1, 0.1])
    assert len(shape["outline"]) == 4
    assert shape["height"] == pytest.approx(0.65)


def test_a_footprint_follows_a_turned_part_rather_than_boxing_it_in(depot):
    from mujoco_mcp import scene_compose

    turned = BLOCKS.replace('size="0.2 0.1 0.1"/>', 'size="0.2 0.1 0.1" euler="0 0 45"/>')
    _add_xml(depot, "turned", turned)
    outline = scene_compose.footprint(Path(srv._load_depot()["turned"]["path"]))["outline"]

    reach = 0.3 * math.sqrt(0.5)
    assert _bounds(outline) == pytest.approx([1 - reach, 1 + reach, -reach, reach], abs=1e-3)
    # A box around it would have corners; the outline does not reach them.
    assert all(abs(x - 1) + abs(y) < 0.3 for x, y in outline)


def test_a_footprint_is_where_the_robot_lands_in_a_composed_scene(depot):
    from mujoco_mcp import scene_compose

    _add_xml(depot, "blocks", BLOCKS)
    outline = scene_compose.footprint(Path(srv._load_depot()["blocks"]["path"]))["outline"]

    model, data = _compiled(
        srv.compose_scene("scene", [{"model": "blocks", "name": "b", "pos": [2, 1, 0], "yaw": 90}])
    )

    # Turned a quarter about the file's origin, then moved: (x, y) -> (2 - y, 1 + x).
    placed = [[2 - y, 1 + x] for x, y in outline]
    base = data.xpos[_body(model, "b_base")]
    assert base[:2].tolist() == pytest.approx([2, 2])
    assert _bounds(placed) == pytest.approx([1.9, 2.1, 1.8, 2.2])


def test_a_model_with_nothing_to_show_has_no_footprint(depot):
    from mujoco_mcp import scene_compose

    _add_xml(
        depot, "bare", '<mujoco><worldbody><geom type="plane" size="1 1 1"/></worldbody></mujoco>'
    )

    assert scene_compose.footprint(Path(srv._load_depot()["bare"]["path"])) is None


def test_the_backend_serves_the_footprint_of_every_depot_model(depot):
    from fastapi.testclient import TestClient

    from web_sota.backend.server import app

    _add_xml(depot, "blocks", BLOCKS)
    _add_robot(depot, "arm")
    registry = srv._load_depot()
    registry["gone"] = {"uri": "x", "path": str(depot / "nowhere.xml"), "metadata": {}}
    srv._save_depot(registry)

    answer = TestClient(app).get("/api/models/footprints").json()["footprints"]

    assert set(answer) == {"blocks", "arm", "gone"}
    assert _bounds(answer["blocks"]["outline"]) == pytest.approx([0.8, 1.2, -0.1, 0.1])
    assert len(answer["arm"]["outline"]) >= 3
    assert answer["gone"] is None
