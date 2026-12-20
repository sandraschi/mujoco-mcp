"""Jobs outlive the server process that started them.

The job table is in memory; before 2026-12-20 a restarted server answered "Job not found" for a
runner that was still stepping, and listed it as completed.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

mujoco = pytest.importorskip("mujoco")

import mujoco_mcp.server as srv  # noqa: E402
from mujoco_mcp import _sim_runner  # noqa: E402

PENDULUM = """<mujoco><worldbody><body pos="0 0 1"><joint name="hinge" type="hinge" axis="0 1 0"/>
<geom type="capsule" size="0.04" fromto="0 0 0 0.6 0 0"/></body></worldbody></mujoco>"""


@pytest.fixture
def orphan(tmp_path, monkeypatch):
    """A runner this server process knows nothing about, as after a restart."""
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "_job_states", {})
    monkeypatch.setattr(srv, "_jobs", {})
    model = tmp_path / "pendulum.xml"
    model.write_text(PENDULUM)
    proc = subprocess.Popen(
        [sys.executable, _sim_runner.__file__, "--model-path", str(model)]
        + ["--job-id", "orphan1", "--jobs-dir", str(tmp_path / "jobs")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 20
    while not (tmp_path / "jobs" / "orphan1" / "state.json").exists():
        assert time.monotonic() < deadline and proc.poll() is None
        time.sleep(0.05)
    yield proc
    proc.kill()
    proc.wait()


def test_a_runner_from_before_a_restart_is_listed_as_active(orphan):
    jobs = srv.list_jobs()

    assert [j["job_id"] for j in jobs["active"]] == ["orphan1"]
    assert jobs["active"][0]["state"] == "running"


def test_a_runner_from_before_a_restart_can_be_stopped(orphan):
    result = srv.stop_sim(job_id="orphan1")

    assert result["success"] is True and result["state"] == "stopped"
    assert orphan.wait(timeout=5) == 0
    assert [j["job_id"] for j in srv.list_jobs()["completed"]] == ["orphan1"]


def test_a_runner_that_died_without_cleanup_is_not_listed_as_active(orphan):
    orphan.kill()
    orphan.wait()
    time.sleep(srv._HEARTBEAT_SECONDS + 0.3)

    jobs = srv.list_jobs()

    assert jobs["active"] == []
    assert jobs["completed"][0]["state"] == "dead"


def test_stopping_a_job_that_never_existed_is_an_error(orphan):
    assert srv.stop_sim(job_id="nope")["success"] is False
    assert srv.stop_sim(job_id="../orphan1")["success"] is False
