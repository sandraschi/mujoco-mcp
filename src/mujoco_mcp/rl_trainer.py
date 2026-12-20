"""RL training for MuJoCo models - optional stable-baselines3 integration.

Runs as its own process (``python rl_trainer.py --model-path ... --job-dir ...``) and reports
through ``<job_dir>/rl_status.json``, so the MCP tool that starts it returns at once.

Rewards are generic by construction; they are honest baselines, not tuned task rewards:

- ``upright``: height of the whole model's centre of mass (stand up, swing up, balance)
- ``forward``: speed of the centre of mass along +x (locomotion)
- ``still``:   negative squared joint speed (hold position)

Each also pays a small cost for control effort.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REWARDS = ("upright", "forward", "still")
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
    xml_path: str, reward: str = "upright", frame_skip: int = 5, max_episode_steps: int = 1000
):
    """Gymnasium env around one MJCF: obs = qpos + qvel, actions in [-1, 1] per actuator."""
    import mujoco
    import numpy as np
    from gymnasium import Env
    from gymnasium.spaces import Box

    if reward not in REWARDS:
        raise ValueError(f"Unknown reward {reward!r}. Supported: {', '.join(REWARDS)}")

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
            mujoco.mj_resetData(self.model, self.data)
            # Small random start so the policy does not overfit to one initial state.
            self.data.qvel[:] = self.np_random.uniform(-0.01, 0.01, self.model.nv)
            mujoco.mj_forward(self.model, self.data)
            self._steps = 0
            return self._obs(), {}

        def step(self, action):
            com_before = self.data.subtree_com[0].copy()
            self.data.ctrl[:] = scale_action(self.model, action)
            for _ in range(frame_skip):
                mujoco.mj_step(self.model, self.data)
            self._steps += 1
            dt = frame_skip * self.model.opt.timestep
            value = step_reward(self.model, self.data, reward, com_before, dt)
            diverged = not (
                np.all(np.isfinite(self.data.qpos)) and np.all(np.isfinite(self.data.qvel))
            )
            if diverged:
                return self._obs() * 0, -10.0, True, False, {"diverged": True}
            return self._obs(), value, False, self._steps >= max_episode_steps, {}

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
    reward: str = "upright",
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
    reward: str = "upright",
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
    parser.add_argument("--reward", default="upright")
    args = parser.parse_args()
    sys.exit(run_job(args.model_path, args.job_dir, args.timesteps, args.algorithm, args.reward))


if __name__ == "__main__":
    main()
