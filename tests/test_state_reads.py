"""Reading state.json while the runner rewrites it.

The runner replaces the file by rename. On Windows an open that lands on that instant is
refused (PermissionError); it works a moment later. A tool must not fail on that.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import mujoco_mcp.server as srv  # noqa: E402


@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "_job_states", {})
    monkeypatch.setattr(srv, "_jobs", {})
    job_dir = tmp_path / "jobs" / "job1"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({"step": 7, "qpos": [0.5]}))
    return job_dir


def _refuse_state_reads(monkeypatch, times: int, name: str = "state.json") -> list[int]:
    """``name`` cannot be opened for the next ``times`` tries, as during a rename on Windows."""
    refused = [0]
    read_text = Path.read_text

    def busy_read_text(self, *args, **kwargs):
        if self.name == name and refused[0] < times:
            refused[0] += 1
            raise PermissionError(13, "Permission denied", str(self))
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy_read_text)
    return refused


def test_get_state_reads_again_when_the_file_is_busy_for_a_moment(job, monkeypatch):
    refused = _refuse_state_reads(monkeypatch, times=2)

    result = srv.get_state("job1")

    assert result["success"] is True
    assert result["step"] == 7
    assert refused[0] == 2


def test_population_results_reads_again_when_a_file_is_busy_for_a_moment(job, monkeypatch):
    _refuse_state_reads(monkeypatch, times=2)

    result = srv.population_results(job_ids=["job1"])

    assert result["success"] is True
    assert result["results"][0]["job_id"] == "job1"
    assert result["results"][0]["status"] == "running"


def test_a_state_caught_half_written_is_read_again(job, monkeypatch):
    whole = (job / "state.json").read_text()
    answers = iter(['{"step": 7, "qp', whole])
    read_text = Path.read_text

    def torn_read_text(self, *args, **kwargs):
        if self.name == "state.json":
            return next(answers)
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", torn_read_text)

    assert srv.get_state("job1")["step"] == 7


def test_get_state_says_so_when_the_file_stays_unreadable(job, monkeypatch):
    monkeypatch.setattr(srv, "_STATE_READ_PAUSE", 0.001)
    _refuse_state_reads(monkeypatch, times=10_000)

    result = srv.get_state("job1")

    assert result["success"] is False
    assert "could not be read" in result["error"]


def test_training_status_reads_again_when_the_file_is_busy_for_a_moment(job, monkeypatch):
    (job / "rl_status.json").write_text(json.dumps({"state": "running", "timesteps_done": 500}))
    refused = _refuse_state_reads(monkeypatch, times=2, name="rl_status.json")

    result = srv.training_status("job1")

    assert result["success"] is True
    assert result["timesteps_done"] == 500
    assert refused[0] == 2


def test_training_status_says_so_when_the_file_stays_unreadable(job, monkeypatch):
    monkeypatch.setattr(srv, "_STATE_READ_PAUSE", 0.001)
    (job / "rl_status.json").write_text("{}")
    _refuse_state_reads(monkeypatch, times=10_000, name="rl_status.json")

    result = srv.training_status("job1")

    assert result["success"] is False
    assert "could not be read" in result["error"]


def test_get_state_without_a_state_file_is_still_no_state(job):
    (job / "state.json").unlink()

    result = srv.get_state("job1")

    assert result["success"] is False
    assert "No state data" in result["error"]
