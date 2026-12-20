"""Sim runner: sweeps, pacing, state writes, frames, geometry metadata."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")

from mujoco_mcp import _sim_runner as runner  # noqa: E402

PENDULUM = """<mujoco model="pendulum">
  <option timestep="0.002"/>
  <worldbody>
    <geom name="floor" type="plane" size="2 2 0.1" rgba="0.8 0.8 0.8 1"/>
    <body name="arm" pos="0 0 1.2">
      <joint name="hinge" type="hinge" axis="0 1 0" damping="0.05"/>
      <geom name="rod" type="capsule" size="0.04" fromto="0 0 0 0.6 0 0" rgba="0.2 0.4 0.8 1"/>
      <geom name="bob" type="sphere" size="0.08" pos="0.6 0 0"/>
      <geom name="hidden" type="box" size="0.1 0.1 0.1" group="3"/>
    </body>
  </worldbody>
  <actuator><motor name="m" joint="hinge"/></actuator>
</mujoco>
"""


@pytest.fixture
def model():
    return mujoco.MjModel.from_xml_string(PENDULUM)


def _run(tmp_path: Path, job_id: str, *extra: str, sweep: dict | None = None) -> Path:
    model_path = tmp_path / "pendulum.xml"
    model_path.write_text(PENDULUM)
    job_dir = tmp_path / "jobs" / job_id
    job_dir.mkdir(parents=True)
    if sweep is not None:
        (job_dir / "sweep.json").write_text(json.dumps(sweep))
    subprocess.run(
        [sys.executable, runner.__file__, "--model-path", str(model_path), "--job-id", job_id]
        + ["--jobs-dir", str(tmp_path / "jobs"), *extra],
        check=False,
        timeout=60,
        capture_output=True,
    )
    return job_dir


# --- parameter sweeps -------------------------------------------------------------------------


def test_sweep_sets_gravity(model):
    runner.apply_sweep(model, {"gravity": -1.62})
    assert model.opt.gravity[2] == pytest.approx(-1.62)


def test_sweep_sets_timestep_damping_and_friction(model):
    runner.apply_sweep(model, {"timestep": 0.001, "damping": 0.5, "friction": 0.3})
    assert model.opt.timestep == pytest.approx(0.001)
    assert model.dof_damping.tolist() == pytest.approx([0.5])
    assert model.geom_friction[:, 0].tolist() == pytest.approx([0.3] * model.ngeom)


def test_sweep_refuses_a_parameter_it_cannot_apply(model):
    with pytest.raises(ValueError, match="wind_speed"):
        runner.apply_sweep(model, {"wind_speed": 3})


def test_population_variants_with_different_gravity_end_in_different_states(tmp_path):
    earth = _run(tmp_path, "earth", "--duration", "0.5", "--speed", "0", sweep={"gravity": -9.81})
    moon = _run(tmp_path, "moon", "--duration", "0.5", "--speed", "0", sweep={"gravity": -1.62})

    q_earth = json.loads((earth / "state.json").read_text())["qpos"][0]
    q_moon = json.loads((moon / "state.json").read_text())["qpos"][0]
    assert (earth / "completed.txt").exists() and not (earth / "error.txt").exists()
    assert abs(q_earth) > abs(q_moon) * 2


def test_unknown_sweep_parameter_fails_the_job_instead_of_running_the_default(tmp_path):
    job = _run(tmp_path, "bad", "--duration", "0.1", "--speed", "0", sweep={"wind_speed": 3})

    assert "wind_speed" in (job / "error.txt").read_text()


# --- pacing ------------------------------------------------------------------------------------


def test_pace_delay_waits_out_the_lead_of_sim_time_over_wall_time():
    assert runner.pace_delay(sim_elapsed=1.0, wall_elapsed=0.25, speed=1.0) == pytest.approx(0.75)
    assert runner.pace_delay(sim_elapsed=1.0, wall_elapsed=0.25, speed=2.0) == pytest.approx(0.25)


def test_pace_delay_never_waits_when_behind_or_unthrottled():
    assert runner.pace_delay(sim_elapsed=1.0, wall_elapsed=3.0, speed=1.0) == 0.0
    assert runner.pace_delay(sim_elapsed=1.0, wall_elapsed=0.0, speed=0.0) == 0.0


def test_runner_does_not_run_ahead_of_real_time_by_default(tmp_path):
    started = time.monotonic()
    job = _run(tmp_path, "rt", "--duration", "1.0")
    wall = time.monotonic() - started

    assert json.loads((job / "state.json").read_text())["time"] == pytest.approx(1.0, abs=0.01)
    assert wall >= 0.95


# --- state writes ------------------------------------------------------------------------------


def test_atomic_write_replaces_content_and_leaves_no_temp_file(tmp_path):
    target = tmp_path / "state.json"
    target.write_text("old")

    runner.atomic_write_text(target, "new")

    assert target.read_text() == "new"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_atomic_write_keeps_the_old_state_when_a_reader_holds_the_file(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text("old")

    def locked(src, dst):
        raise PermissionError("reader has the file open")  # Windows sharing violation

    monkeypatch.setattr(runner.os, "replace", locked)

    runner.atomic_write_text(target, "new")

    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


# --- frames ------------------------------------------------------------------------------------


def test_prune_frames_keeps_only_the_newest(tmp_path):
    for step in range(0, 500, 50):
        (tmp_path / f"frame_{step:08d}.png").write_bytes(b"x")

    runner.prune_frames(tmp_path, keep=3)

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "frame_00000350.png",
        "frame_00000400.png",
        "frame_00000450.png",
    ]


def test_job_survives_when_offscreen_rendering_is_unavailable(tmp_path):
    # Without a GL context mujoco.Renderer raises mujoco.FatalError, which is not a RuntimeError.
    job = _run(tmp_path, "render", "--render", "--duration", "0.2", "--speed", "0")

    assert (job / "completed.txt").exists()
    assert not (job / "error.txt").exists()
    assert json.loads((job / "state.json").read_text())["step"] == 100


# --- geometry for the 3D viewer ----------------------------------------------------------------


def test_geom_specs_describe_visible_primitives_in_their_body_frame(model):
    specs = {g["name"]: g for g in runner.geom_specs(model)}

    assert specs["floor"]["type"] == "plane" and specs["floor"]["body"] == 0
    assert specs["rod"]["type"] == "capsule"
    assert specs["rod"]["size"][:2] == pytest.approx([0.04, 0.3])
    assert specs["rod"]["pos"] == pytest.approx([0.3, 0, 0])
    assert specs["rod"]["rgba"] == pytest.approx([0.2, 0.4, 0.8, 1])
    assert specs["bob"]["type"] == "sphere" and specs["bob"]["body"] == 1
    assert len(specs["bob"]["quat"]) == 4


def test_geom_specs_leave_out_collision_only_groups(model):
    assert "hidden" not in {g["name"] for g in runner.geom_specs(model)}


def test_runner_metadata_carries_the_geoms(tmp_path):
    job = _run(tmp_path, "meta", "--duration", "0.05", "--speed", "0")

    meta = json.loads((job / "metadata.json").read_text())
    assert {g["type"] for g in meta["geoms"]} == {"plane", "capsule", "sphere"}
