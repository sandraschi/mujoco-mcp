"""Per-robot training tasks for the seeded models.

The generic rewards (upright / forward / still) know nothing about a robot. A task adds what
makes a reward trainable: which coordinates are the root, when the robot has fallen, and the
weights. The five Gymnasium models follow Gymnasium's own v5 definitions; Go2 and H1 are basic
"move forward, stay up, spend little" tasks.
"""

from __future__ import annotations

import numpy as np
import pytest

mujoco = pytest.importorskip("mujoco")

import mujoco_mcp.server as srv  # noqa: E402
from mujoco_mcp import rl_trainer as rl  # noqa: E402

HOPPER_LIKE = """<mujoco model="hopper"><option timestep="0.002"/><worldbody>
<body name="torso" pos="0 0 1.25">
  <joint name="rootx" type="slide" axis="1 0 0"/><joint name="rootz" type="slide" axis="0 0 1" ref="1.25"/>
  <joint name="rooty" type="hinge" axis="0 1 0"/>
  <geom type="capsule" size="0.05" fromto="0 0 -0.2 0 0 0.2"/>
  <body name="leg" pos="0 0 -0.2"><joint name="knee" type="hinge" axis="0 1 0"/>
    <geom type="capsule" size="0.04" fromto="0 0 0 0 0 -0.5"/></body>
</body></worldbody>
<actuator><motor joint="knee" ctrlrange="-1 1" ctrllimited="true"/></actuator></mujoco>"""

QUADRUPED = """<mujoco model="go2 scene"><worldbody><geom type="plane" size="5 5 0.1"/>
<body name="base" pos="0 0 0.3"><freejoint/><geom type="box" size="0.2 0.1 0.05"/>
  <body name="leg" pos="0.1 0 0"><joint name="hip" type="hinge" axis="0 1 0"/>
    <geom type="capsule" size="0.02" fromto="0 0 0 0 0 -0.2"/></body></body></worldbody>
<actuator><motor joint="hip" ctrlrange="-20 20" ctrllimited="true"/></actuator>
<keyframe><key name="home" qpos="0 0 0.27 1 0 0 0 0.4"/></keyframe></mujoco>"""


def _sim(xml):
    model = mujoco.MjModel.from_xml_string(xml)
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    return model, data


def _write(tmp_path, xml, name="m.xml"):
    path = tmp_path / name
    path.write_text(xml)
    return str(path)


# --- choosing a task -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model_attr", "task"),
    [
        ("inverted pendulum", "cartpole"),
        ("hopper", "hopper"),
        ("walker2d", "walker2d"),
        ("ant", "ant"),
        ("humanoid", "humanoid"),
        ("go2 scene", "go2"),
        ("h1 scene", "h1"),
    ],
)
def test_seeded_models_are_recognised_by_the_name_inside_the_file(tmp_path, model_attr, task):
    path = _write(tmp_path, f'<mujoco model="{model_attr}"><worldbody/></mujoco>')
    assert rl.task_for_model(path) == task


def test_an_unknown_model_has_no_task(tmp_path):
    assert (
        rl.task_for_model(_write(tmp_path, '<mujoco model="my arm"><worldbody/></mujoco>')) is None
    )


def test_auto_resolves_to_the_task_or_falls_back_to_upright(tmp_path):
    assert rl.resolve_reward("auto", _write(tmp_path, HOPPER_LIKE)) == "hopper"
    other = _write(tmp_path, '<mujoco model="my arm"><worldbody/></mujoco>', "o.xml")
    assert rl.resolve_reward("auto", other) == "upright"
    assert rl.resolve_reward("forward", other) == "forward"


def test_a_task_for_another_robot_is_refused(tmp_path):
    with pytest.raises(ValueError, match="hopper"):
        rl.resolve_reward("ant", _write(tmp_path, HOPPER_LIKE))


# --- what a task rewards --------------------------------------------------------------------------


def test_hopper_is_paid_for_forward_speed_plus_staying_up_minus_effort():
    model, data = _sim(HOPPER_LIKE)
    task = rl.TASKS["hopper"]
    data.qpos[0] = 0.02  # moved 2 cm in the step
    reward, healthy = rl.task_reward(
        task, model, data, x_before=0.0, action=np.array([0.5]), dt=0.008
    )

    assert healthy is True
    assert reward == pytest.approx(0.02 / 0.008 + 1.0 - 1e-3 * 0.25)


def test_hopper_that_dropped_below_its_healthy_height_is_unhealthy_and_unpaid_for_it():
    model, data = _sim(HOPPER_LIKE)
    data.qpos[1] = 0.5
    reward, healthy = rl.task_reward(rl.TASKS["hopper"], model, data, 0.0, np.zeros(1), 0.008)

    assert healthy is False and reward == pytest.approx(0.0)


def test_hopper_that_pitched_over_is_unhealthy():
    model, data = _sim(HOPPER_LIKE)
    data.qpos[2] = 0.5
    assert rl.task_reward(rl.TASKS["hopper"], model, data, 0.0, np.zeros(1), 0.008)[1] is False


def test_quadruped_on_its_back_is_unhealthy_even_at_standing_height():
    model, data = _sim(QUADRUPED)
    data.qpos[3:7] = [0, 1, 0, 0]  # rolled 180 degrees
    assert rl.task_reward(rl.TASKS["go2"], model, data, 0.0, np.zeros(1), 0.02)[1] is False
    data.qpos[3:7] = [1, 0, 0, 0]
    assert rl.task_reward(rl.TASKS["go2"], model, data, 0.0, np.zeros(1), 0.02)[1] is True


def test_cartpole_is_paid_one_per_step_while_the_pole_is_near_vertical():
    cart = (
        '<mujoco model="inverted pendulum"><worldbody><body><joint type="slide" axis="1 0 0"/>'
        '<geom size="0.1"/><body><joint type="hinge" axis="0 1 0"/><geom size="0.05" pos="0 0 0.5"/>'
        "</body></body></worldbody></mujoco>"
    )
    model, data = _sim(cart)
    task = rl.TASKS["cartpole"]
    assert rl.task_reward(task, model, data, 0.0, np.zeros(0), 0.04) == (pytest.approx(1.0), True)
    data.qpos[1] = 0.3
    assert rl.task_reward(task, model, data, 0.0, np.zeros(0), 0.04)[1] is False


# --- the environment ------------------------------------------------------------------------------


def test_task_episode_terminates_when_the_robot_falls(tmp_path):
    pytest.importorskip("gymnasium")
    env = rl.make_env(_write(tmp_path, HOPPER_LIKE), reward="hopper")
    env.reset(seed=0)
    env.unwrapped.data.qpos[1] = 0.3  # collapsed

    _, _, terminated, truncated, info = env.step(np.zeros(1, dtype=np.float32))

    assert terminated is True and truncated is False and info["healthy"] is False


def test_task_with_a_home_keyframe_starts_from_it(tmp_path):
    pytest.importorskip("gymnasium")
    env = rl.make_env(_write(tmp_path, QUADRUPED), reward="auto")
    obs, _ = env.reset(seed=0)

    assert env.unwrapped.data.qpos[2] == pytest.approx(0.27, abs=0.02)
    assert env.unwrapped.data.qpos[7] == pytest.approx(0.4, abs=0.02)
    assert obs.shape == env.observation_space.shape


def test_generic_reward_still_works_on_a_model_that_has_a_task(tmp_path):
    pytest.importorskip("gymnasium")
    env = rl.make_env(_write(tmp_path, HOPPER_LIKE), reward="upright")
    env.reset(seed=0)
    env.unwrapped.data.qpos[1] = 0.3

    assert env.step(np.zeros(1, dtype=np.float32))[2] is False  # generic rewards never terminate


# --- the tool -------------------------------------------------------------------------------------


@pytest.fixture
def depot(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)
    (tmp_path / "jobs").mkdir()
    assert srv.load_model(uri=_write(tmp_path, HOPPER_LIKE, "hopper.xml"), name="hop")["success"]
    monkeypatch.setattr(srv, "_rl_extras_missing", lambda: None)
    spawned = []
    monkeypatch.setattr(srv.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))
    return spawned


def test_train_policy_picks_the_robot_task_by_default_and_says_which(depot):
    result = srv.train_policy(model_name="hop")

    assert result["success"] is True and result["reward"] == "hopper"
    assert depot[0][depot[0].index("--reward") + 1] == "hopper"


def test_train_policy_refuses_a_task_for_another_robot(depot):
    result = srv.train_policy(model_name="hop", reward="humanoid")

    assert result["success"] is False and depot == []
