"""What the desktop app's packaged backend relies on, checked from source."""

import os
import subprocess
import sys
from pathlib import Path

import web_sota.backend.routes.sim_ws as sim_ws
import web_sota.backend.server as backend
from mujoco_mcp import server

REPO = Path(__file__).resolve().parent.parent


def test_entry_point_runs_the_sim_runner(tmp_path):
    """Packaged, sys.executable is the backend itself, so it must run the runner it is given."""
    model = tmp_path / "ball.xml"
    model.write_text(
        '<mujoco><worldbody><body pos="0 0 1"><freejoint/><geom size=".1"/></body></worldbody></mujoco>'
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("COV_", "COVERAGE"))}
    result = subprocess.run(
        [
            *(sys.executable, str(REPO / "run_server.py")),
            str(REPO / "src" / "mujoco_mcp" / "_sim_runner.py"),
            *("--model-path", str(model), "--job-id", "job1", "--jobs-dir", str(tmp_path)),
            *("--headless", "--duration", "0.05", "--speed", "0"),
        ],
        env={**env, "MUJOCO_MCP_PORT": "1"},  # the app sets it: it must not start a server
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "job1" / "state.json").exists()


def test_every_part_of_the_backend_uses_the_same_job_folder():
    assert backend._JOBS_DIR == sim_ws._JOBS_DIR == server.JOBS_DIR


def test_packaged_backend_keeps_its_data_in_app_data(tmp_path, monkeypatch):
    assert server._data_root() == REPO
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert server._data_root() == tmp_path / "com.sandraschi.mujoco-mcp"
