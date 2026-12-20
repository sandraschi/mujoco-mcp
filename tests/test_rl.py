"""RL training: the reward must mean something, and training must not block the tool call.

Before 2026-12-20 every model was rewarded with ``qpos[0] - |qvel[0]|`` (a number with no
meaning for most models), actions were clipped to [-1, 1] whatever the actuator range, and
train_policy held the MCP call open for the whole training run.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

mujoco = pytest.importorskip("mujoco")

import mujoco_mcp.server as srv  # noqa: E402
from mujoco_mcp import rl_trainer  # noqa: E402

CART = """<mujoco><option timestep="0.01"/><worldbody>
<body name="cart" pos="0 0 1"><joint name="slide" type="slide" axis="1 0 0"/>
<geom type="box" size="0.1 0.1 0.1" mass="1"/>
<body name="pole"><joint name="hinge" type="hinge" axis="0 1 0"/>
<geom type="capsule" size="0.02" fromto="0 0 0 0 0 0.6" mass="1"/></body></body></worldbody>
<actuator><motor name="push" joint="slide" ctrlrange="-20 20" ctrllimited="true"/></actuator>
</mujoco>"""


@pytest.fixture
def sim():
    model = mujoco.MjModel.from_xml_string(CART)
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    return model, data


def test_upright_reward_is_higher_with_the_pole_up_than_hanging_down(sim):
    model, data = sim
    up = rl_trainer.step_reward(model, data, "upright", com_before=data.subtree_com[0].copy())
    data.qpos[1] = np.pi
    mujoco.mj_forward(model, data)
    down = rl_trainer.step_reward(model, data, "upright", com_before=data.subtree_com[0].copy())

    assert up > down + 0.2


def test_forward_reward_is_the_speed_of_the_centre_of_mass_along_x(sim):
    model, data = sim
    before = data.subtree_com[0].copy()
    data.qpos[0] += 0.05
    mujoco.mj_forward(model, data)

    reward = rl_trainer.step_reward(model, data, "forward", com_before=before, dt=0.05)

    assert reward == pytest.approx(1.0, abs=1e-6)


def test_control_effort_is_penalised(sim):
    model, data = sim
    com = data.subtree_com[0].copy()
    idle = rl_trainer.step_reward(model, data, "still", com_before=com)
    data.ctrl[0] = 20.0
    busy = rl_trainer.step_reward(model, data, "still", com_before=com)

    assert busy < idle


def test_unknown_reward_is_refused(sim):
    model, data = sim
    with pytest.raises(ValueError, match="spin"):
        rl_trainer.step_reward(model, data, "spin", com_before=data.subtree_com[0].copy())


def test_unit_actions_are_scaled_to_the_actuator_range(sim):
    model, _ = sim
    assert rl_trainer.scale_action(model, np.array([1.0])) == pytest.approx([20.0])
    assert rl_trainer.scale_action(model, np.array([-0.5])) == pytest.approx([-10.0])
    assert rl_trainer.scale_action(model, np.array([7.0])) == pytest.approx([20.0])


def test_env_episode_is_truncated_not_terminated_at_the_step_limit(tmp_path):
    pytest.importorskip("gymnasium")
    path = tmp_path / "cart.xml"
    path.write_text(CART)
    env = rl_trainer.make_env(str(path), reward="upright", max_episode_steps=3)
    obs, _ = env.reset(seed=0)
    assert obs.shape == env.observation_space.shape == (4,)

    flags = [env.step(env.action_space.sample())[2:4] for _ in range(3)]

    assert flags == [(False, False), (False, False), (False, True)]


@pytest.fixture
def depot(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "MODEL_DIR", tmp_path / "models")
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "DEPOT_FILE", tmp_path / "models" / ".depot" / "registry.json")
    srv.DEPOT_FILE.parent.mkdir(parents=True)
    (tmp_path / "jobs").mkdir()
    src = tmp_path / "cart.xml"
    src.write_text(CART)
    assert srv.load_model(uri=str(src), name="cart")["success"]
    return tmp_path


def test_train_policy_refuses_an_unknown_reward_without_starting_a_job(depot):
    result = srv.train_policy(model_name="cart", reward="spin")

    assert result["success"] is False and "spin" in result["error"]
    assert list((depot / "jobs").iterdir()) == []


def test_train_policy_returns_at_once_with_a_job_to_poll(depot, monkeypatch):
    monkeypatch.setattr(srv, "_rl_extras_missing", lambda: None)
    spawned = []
    monkeypatch.setattr(srv.subprocess, "Popen", lambda cmd, **kw: spawned.append(cmd))

    result = srv.train_policy(model_name="cart", algorithm="sac", total_timesteps=1234)

    assert result["success"] is True and result["state"] == "running"
    assert "--timesteps" in spawned[0] and "1234" in spawned[0]
    status = srv.training_status(job_id=result["job_id"])
    assert status["state"] == "running" and status["algorithm"] == "SAC"


def test_training_status_reports_what_the_trainer_wrote(depot):
    job = depot / "jobs" / "rl_cart_abc123"
    job.mkdir()
    (job / "rl_status.json").write_text(
        json.dumps({"state": "completed", "timesteps_done": 500, "model_saved": "policy.zip"})
    )

    status = srv.training_status(job_id="rl_cart_abc123")

    assert status["success"] is True
    assert (status["state"], status["timesteps_done"]) == ("completed", 500)


def test_training_status_for_an_unknown_job_is_an_error(depot):
    assert srv.training_status(job_id="rl_nope")["success"] is False


def test_trainer_records_failure_when_training_raises(tmp_path, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("no torch here")

    monkeypatch.setattr(rl_trainer, "train_rl_policy", boom)

    code = rl_trainer.run_job(
        model_path="x.xml", job_dir=str(tmp_path), total_timesteps=10, algorithm="PPO"
    )

    status = json.loads((tmp_path / "rl_status.json").read_text())
    assert code == 1
    assert status["state"] == "failed" and "no torch here" in status["error"]
