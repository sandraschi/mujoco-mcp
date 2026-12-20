"""RL training for MuJoCo models - optional stable-baselines3 integration.

Runs as its own process (``python rl_trainer.py --model-path ... --job-dir ...``) and reports
through ``<job_dir>/rl_status.json``, so the MCP tool that starts it returns at once.

Two kinds of reward:

- Generic, for any model: ``upright`` (height of the centre of mass), ``forward`` (its speed
  along +x), ``still`` (negative squared joint speed), each minus a small control cost. They
  never end an episode early.
- Tasks, for the seeded robots (see TASKS): forward speed of the root, a bonus while the robot
  is "healthy" (root height, pitch or uprightness in range), minus control effort; the episode
  ends when it falls. cartpole, hopper, walker2d, ant and humanoid use Gymnasium's v5
  definitions. go2 and h1 are basic locomotion tasks of the same shape, not tuned gaits.

``auto`` picks the task for a recognised model and ``upright`` otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from math import inf
from pathlib import Path

REWARDS = ("upright", "forward", "still")


@dataclass(frozen=True)
class Task:
    """Reward weights and the "has it fallen" test for one robot."""

    forward: float = 0.0  # x speed of the root (qpos[0])
    healthy: float = 0.0  # paid each step the robot is healthy
    ctrl: float = 0.0  # x sum of squared actions (actions are in [-1, 1])
    z_index: int | None = None  # qpos index of the root height
    z_range: tuple[float, float] = (-inf, inf)
    angle_index: int | None = None  # qpos index of a pitch/pole angle
    angle_limit: float = inf
    upright_min: float | None = None  # free-joint root: its z axis must point this far up
    frame_skip: int = 5
    noise: float = 0.005
    keyframe: bool = False  # start from the model's first keyframe ("home")


TASKS: dict[str, Task] = {
    # Gymnasium v5 definitions
    "cartpole": Task(healthy=1.0, angle_index=1, angle_limit=0.2, frame_skip=2, noise=0.01),
    "hopper": Task(
        1.0, 1.0, 1e-3, z_index=1, z_range=(0.7, inf), angle_index=2, angle_limit=0.2, frame_skip=4
    ),
    "walker2d": Task(
        1.0, 1.0, 1e-3, z_index=1, z_range=(0.8, 2.0), angle_index=2, angle_limit=1.0, frame_skip=4
    ),
    "ant": Task(1.0, 1.0, 0.5, z_index=2, z_range=(0.2, 1.0), noise=0.1),
    "humanoid": Task(1.25, 5.0, 0.1, z_index=2, z_range=(1.0, 2.0), noise=0.01),
    # Same shape for the Menagerie Unitree robots; basic, not tuned gaits
    "go2": Task(
        1.0,
        1.0,
        0.01,
        z_index=2,
        z_range=(0.15, 0.6),
        upright_min=0.5,
        frame_skip=10,
        noise=0.01,
        keyframe=True,
    ),
    "h1": Task(
        1.25,
        5.0,
        0.01,
        z_index=2,
        z_range=(0.6, 1.3),
        upright_min=0.6,
        frame_skip=10,
        noise=0.01,
        keyframe=True,
    ),
}

# <mujoco model="..."> of the seeded files -> task
MODEL_TASKS = {
    "inverted pendulum": "cartpole",
    "hopper": "hopper",
    "walker2d": "walker2d",
    "ant": "ant",
    "humanoid": "humanoid",
    "go2 scene": "go2",
    "go2": "go2",
    "h1 scene": "h1",
    "h1": "h1",
}
REWARD_CHOICES = ("auto", *REWARDS, *TASKS)


def task_for_model(xml_path: str) -> str | None:
    """The task that fits a model file, recognised by its ``<mujoco model="...">`` name."""
    try:
        name = ET.parse(xml_path).getroot().get("model", "")
    except (ET.ParseError, OSError):
        return None
    return MODEL_TASKS.get(name.strip().lower())


def resolve_reward(reward: str, xml_path: str) -> str:
    """Turn ``auto`` into a concrete reward and refuse a task meant for another robot."""
    fitting = task_for_model(xml_path)
    if reward == "auto":
        return fitting or "upright"
    if reward in TASKS and reward != fitting:
        raise ValueError(
            f"Task '{reward}' does not fit this model"
            + (f" (it is recognised as '{fitting}')" if fitting else " (no task is known for it)")
            + f". Use 'auto' or a generic reward: {', '.join(REWARDS)}"
        )
    if reward not in REWARD_CHOICES:
        raise ValueError(f"Unknown reward {reward!r}. Supported: {', '.join(REWARD_CHOICES)}")
    return reward


def task_reward(task: Task, model, data, x_before: float, action, dt: float) -> tuple[float, bool]:
    """(reward, healthy) for the step that moved the root from ``x_before``."""
    import numpy as np

    healthy = bool(np.all(np.isfinite(data.qpos)) and np.all(np.isfinite(data.qvel)))
    if healthy and task.z_index is not None:
        healthy = task.z_range[0] < float(data.qpos[task.z_index]) < task.z_range[1]
    if healthy and task.angle_index is not None:
        healthy = abs(float(data.qpos[task.angle_index])) <= task.angle_limit
    if healthy and task.upright_min is not None:
        _, qx, qy, _ = data.qpos[3:7]
        healthy = 1.0 - 2.0 * float(qx * qx + qy * qy) > task.upright_min
    forward = task.forward * (float(data.qpos[0]) - x_before) / dt if task.forward else 0.0
    effort = task.ctrl * float(np.sum(np.square(action)))
    return forward + (task.healthy if healthy else 0.0) - effort, healthy


ALGORITHMS = ("PPO", "SAC")
_CTRL_COST = 0.01


def _ctrl_scale(model):
    """Per-actuator magnitude a unit action maps to: the ctrlrange where limited, else 1."""
    import numpy as np

    scale = np.ones(model.nu)
    for i in range(model.nu):
        if model.actuator_ctrllimited[i]:
            lo, hi = model.actuator_ctrlrange[i]
            scale[i] = max(abs(lo), abs(hi)) or 1.0
    return scale


def scale_action(model, action):
    """Map a policy action in [-1, 1] onto each actuator's control range."""
    import numpy as np

    return np.clip(np.asarray(action, dtype=float), -1.0, 1.0) * _ctrl_scale(model)


def step_reward(model, data, kind: str, com_before, dt: float | None = None) -> float:
    """Reward for the step that moved the centre of mass from ``com_before`` to where it is."""
    import numpy as np

    if kind not in REWARDS:
        raise ValueError(f"Unknown reward {kind!r}. Supported: {', '.join(REWARDS)}")
    com = data.subtree_com[0]
    if kind == "upright":
        task = float(com[2])
    elif kind == "forward":
        task = float((com[0] - com_before[0]) / (dt or model.opt.timestep))
    else:
        task = -float(np.sum(np.square(data.qvel)))
    effort = float(np.mean(np.square(data.ctrl / _ctrl_scale(model)))) if model.nu else 0.0
    return task - _CTRL_COST * effort


def make_env(
    xml_path: str,
    reward: str = "auto",
    frame_skip: int | None = None,
    max_episode_steps: int = 1000,
):
    """Gymnasium env around one MJCF: obs = qpos + qvel, actions in [-1, 1] per actuator."""
    import mujoco
    import numpy as np
    from gymnasium import Env
    from gymnasium.spaces import Box

    reward = resolve_reward(reward, xml_path)
    task = TASKS.get(reward)
    skip = frame_skip or (task.frame_skip if task else 5)
    noise = task.noise if task else 0.01

    class MuJoCoEnv(Env):
        metadata = {"render_modes": []}  # noqa: RUF012 - gymnasium convention

        def __init__(self):
            super().__init__()
            self.model = mujoco.MjModel.from_xml_path(xml_path)
            self.data = mujoco.MjData(self.model)
            if self.model.nu == 0:
                raise ValueError("Model has no actuators - there is nothing for a policy to do")
            self.action_space = Box(-1.0, 1.0, shape=(self.model.nu,), dtype=np.float32)
            n_obs = self.model.nq + self.model.nv
            self.observation_space = Box(-np.inf, np.inf, shape=(n_obs,), dtype=np.float32)
            self._steps = 0

        def _obs(self):
            return np.concatenate([self.data.qpos, self.data.qvel]).astype(np.float32)

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            if task and task.keyframe and self.model.nkey:
                mujoco.mj_resetDataKeyframe(self.model, self.data, 0)
            else:
                mujoco.mj_resetData(self.model, self.data)
            # Small random start so the policy does not overfit to one initial state.
            self.data.qvel[:] += self.np_random.uniform(-noise, noise, self.model.nv)
            mujoco.mj_forward(self.model, self.data)
            self._steps = 0
            return self._obs(), {}

        def step(self, action):
            com_before = self.data.subtree_com[0].copy()
            x_before = float(self.data.qpos[0])
            action = np.clip(np.asarray(action, dtype=float), -1.0, 1.0)
            self.data.ctrl[:] = scale_action(self.model, action)
            for _ in range(skip):
                mujoco.mj_step(self.model, self.data)
            self._steps += 1
            dt = skip * self.model.opt.timestep
            truncated = self._steps >= max_episode_steps
            if task:
                value, healthy = task_reward(task, self.model, self.data, x_before, action, dt)
                obs = self._obs() if np.all(np.isfinite(self.data.qpos)) else self._obs() * 0
                return obs, value, not healthy, truncated and healthy, {"healthy": healthy}
            diverged = not (
                np.all(np.isfinite(self.data.qpos)) and np.all(np.isfinite(self.data.qvel))
            )
            if diverged:
                return self._obs() * 0, -10.0, True, False, {"diverged": True}
            value = step_reward(self.model, self.data, reward, com_before, dt)
            return self._obs(), value, False, truncated, {}

    return MuJoCoEnv()


def write_status(job_dir: str | Path, **fields) -> None:
    """Replace rl_status.json atomically, keeping fields written earlier."""
    path = Path(job_dir) / "rl_status.json"
    current = {}
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            current = {}
    current.update(fields, updated_at=time.time())
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(current, indent=2), encoding="utf-8")
    for _ in range(20):  # Windows refuses the rename while a reader has the file open
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)


def train_rl_policy(
    model_path: str,
    job_dir: str,
    total_timesteps: int = 50000,
    algorithm: str = "PPO",
    reward: str = "auto",
) -> dict:
    """Train in this process and save ``<job_dir>/rl_logs/policy.zip``.

    Requires the ``rl`` dependency group (stable-baselines3).
    """
    from stable_baselines3 import PPO, SAC
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.monitor import Monitor

    class Progress(BaseCallback):
        def _on_step(self) -> bool:
            if self.num_timesteps % 1000 < self.training_env.num_envs:
                rewards = [ep["r"] for ep in self.model.ep_info_buffer or []]
                write_status(
                    job_dir,
                    timesteps_done=int(self.num_timesteps),
                    mean_episode_reward=float(sum(rewards) / len(rewards)) if rewards else None,
                )
            return True

    algo = algorithm.upper()
    reward = resolve_reward(reward, model_path)
    cls = {"PPO": PPO, "SAC": SAC}[algo]
    env = Monitor(make_env(model_path, reward=reward))
    model = cls("MlpPolicy", env, verbose=0)

    log_dir = Path(job_dir) / "rl_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    model.learn(total_timesteps=total_timesteps, progress_bar=False, callback=Progress())
    model.save(str(log_dir / "policy.zip"))
    rewards = [ep["r"] for ep in model.ep_info_buffer or []]

    return {
        "algorithm": algo,
        "reward": reward,
        "total_timesteps": total_timesteps,
        "timesteps_done": int(model.num_timesteps),
        "mean_episode_reward": float(sum(rewards) / len(rewards)) if rewards else None,
        "model_saved": str(log_dir / "policy.zip"),
    }


def run_job(
    model_path: str,
    job_dir: str,
    total_timesteps: int,
    algorithm: str,
    reward: str = "auto",
) -> int:
    """Train and record the outcome in rl_status.json. Returns the process exit code."""
    Path(job_dir).mkdir(parents=True, exist_ok=True)
    write_status(job_dir, state="running", pid=os.getpid())
    try:
        result = train_rl_policy(
            model_path=model_path,
            job_dir=job_dir,
            total_timesteps=total_timesteps,
            algorithm=algorithm,
            reward=reward,
        )
    except BaseException as e:  # noqa: BLE001 - record every way training can end
        write_status(job_dir, state="failed", error=f"{type(e).__name__}: {e}")
        return 1
    write_status(job_dir, state="completed", **result)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--job-dir", required=True)
    parser.add_argument("--timesteps", type=int, default=50000)
    parser.add_argument("--algorithm", default="PPO")
    parser.add_argument("--reward", default="auto")
    args = parser.parse_args()
    sys.exit(run_job(args.model_path, args.job_dir, args.timesteps, args.algorithm, args.reward))


if __name__ == "__main__":
    main()
