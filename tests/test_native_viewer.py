"""MuJoCo's own desktop viewer window, opened on a running job.

The window lives in the runner process (it needs that process's model and data). The server
asks for it with signal files, like recording. Without a display MuJoCo does not raise, it
ends the process, so the runner has to find that out before it tries.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco")

import mujoco_mcp.server as srv  # noqa: E402
from mujoco_mcp import _sim_runner as runner  # noqa: E402

PENDULUM = """<mujoco><worldbody><body pos="0 0 1"><joint name="hinge" type="hinge" axis="0 1 0"/>
<geom type="capsule" size="0.04" fromto="0 0 0 0.6 0 0"/></body></worldbody></mujoco>"""


class FakeWindow:
    def __init__(self):
        self.running = True
        self.syncs = 0
        self.locks = 0

    def is_running(self):
        return self.running

    def sync(self):
        self.syncs += 1

    def close(self):
        self.running = False

    def lock(self):
        window = self

        class _Lock:
            def __enter__(self):
                window.locks += 1

            def __exit__(self, *exc):
                return False

        return _Lock()


class FakeLauncher:
    def __init__(self):
        self.calls = []
        self.window = FakeWindow()

    def __call__(self, model, data):
        self.calls.append((model, data))
        return self.window


@pytest.fixture
def sim(tmp_path):
    model = mujoco.MjModel.from_xml_string(PENDULUM)
    return tmp_path, model, mujoco.MjData(model)


def _status(job_dir: Path) -> dict:
    return json.loads((job_dir / "viewer.json").read_text(encoding="utf-8"))


def _request(job_dir: Path, action: str, request: str = "r1") -> None:
    (job_dir / f"viewer_{action}.signal").write_text(request, encoding="utf-8")


# --- the bridge inside the runner -------------------------------------------------------------


def test_an_open_request_opens_a_window_on_the_jobs_model_and_data(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open", "abc")

    viewer.poll()

    assert launch.calls == [(model, data)]
    assert _status(job_dir)["state"] == "open"
    assert _status(job_dir)["request"] == "abc"
    assert not (job_dir / "viewer_open.signal").exists()


def test_without_a_display_the_viewer_is_never_launched(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: False)
    _request(job_dir, "open")

    viewer.poll()

    assert launch.calls == []
    assert _status(job_dir)["state"] == "unavailable"
    assert "display" in _status(job_dir)["reason"]


def test_a_launcher_that_raises_is_reported_and_the_runner_goes_on(sim):
    job_dir, model, data = sim

    def launch(model, data):
        raise RuntimeError("no GL context")

    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open")

    viewer.poll()

    assert _status(job_dir)["state"] == "unavailable"
    assert "no GL context" in _status(job_dir)["reason"]


def test_a_second_open_request_does_not_open_a_second_window(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open", "first")
    viewer.poll()
    _request(job_dir, "open", "second")

    viewer.poll()

    assert len(launch.calls) == 1
    assert _status(job_dir) == {**_status(job_dir), "state": "open", "request": "second"}


def test_a_close_request_closes_the_window(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open")
    viewer.poll()
    _request(job_dir, "close", "bye")

    viewer.poll()

    assert launch.window.running is False
    assert _status(job_dir)["state"] == "closed"
    assert _status(job_dir)["request"] == "bye"


def test_a_window_the_user_closed_is_reported_closed(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open")
    viewer.poll()
    launch.window.running = False

    viewer.poll()

    assert _status(job_dir)["state"] == "closed"
    assert "window" in _status(job_dir)["reason"]


def test_stepping_takes_the_windows_lock_only_while_one_is_open(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)

    with viewer.lock():
        pass
    assert launch.window.locks == 0

    _request(job_dir, "open")
    viewer.poll()
    with viewer.lock():
        pass
    assert launch.window.locks == 1


def test_the_window_is_redrawn_at_most_sixty_times_a_second(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open")
    viewer.poll()

    viewer.sync(now=10.0)
    viewer.sync(now=10.001)
    viewer.sync(now=10.002)
    viewer.sync(now=10.02)

    assert launch.window.syncs == 2


def test_shutdown_closes_an_open_window(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    _request(job_dir, "open")
    viewer.poll()

    viewer.shutdown()

    assert launch.window.running is False
    assert _status(job_dir)["state"] == "closed"


# --- the real runner --------------------------------------------------------------------------

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="uses X11 DISPLAY and xvfb")


def _start_runner(tmp_path: Path, env: dict, prefix: list[str]) -> tuple[subprocess.Popen, Path]:
    model = tmp_path / "pendulum.xml"
    model.write_text(PENDULUM)
    job_dir = tmp_path / "jobs" / "job1"
    proc = subprocess.Popen(
        [*prefix, sys.executable, runner.__file__, "--model-path", str(model)]
        + ["--job-id", "job1", "--jobs-dir", str(tmp_path / "jobs")],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _wait(lambda: (job_dir / "state.json").exists(), proc)
    return proc, job_dir


def _wait(condition, proc: subprocess.Popen, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert proc.poll() is None, "the runner died"
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def _step(job_dir: Path) -> int:
    return json.loads((job_dir / "state.json").read_text(encoding="utf-8"))["step"]


@pytest.fixture
def headless_env(monkeypatch):
    import os

    env = dict(os.environ)
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    return env


@linux_only
def test_a_runner_without_a_display_refuses_the_window_and_keeps_stepping(tmp_path, headless_env):
    proc, job_dir = _start_runner(tmp_path, headless_env, [])
    try:
        _request(job_dir, "open")
        _wait(lambda: (job_dir / "viewer.json").exists(), proc)
        assert _status(job_dir)["state"] == "unavailable"
        before = _step(job_dir)
        _wait(lambda: _step(job_dir) > before, proc)
    finally:
        proc.kill()
        proc.wait()


@linux_only
@pytest.mark.skipif(shutil.which("xvfb-run") is None, reason="needs xvfb-run")
def test_a_runner_with_a_display_opens_and_closes_the_real_window(tmp_path, headless_env):
    proc, job_dir = _start_runner(tmp_path, headless_env, ["xvfb-run", "-a"])
    try:
        _request(job_dir, "open", "open1")
        _wait(lambda: (job_dir / "viewer.json").exists(), proc)
        assert _status(job_dir)["state"] == "open"
        before = _step(job_dir)
        _wait(lambda: _step(job_dir) > before + 50, proc)

        _request(job_dir, "close", "close1")
        _wait(lambda: _status(job_dir)["request"] == "close1", proc)
        assert _status(job_dir)["state"] == "closed"
        before = _step(job_dir)
        _wait(lambda: _step(job_dir) > before, proc)
    finally:
        (job_dir / "stop.signal").touch()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


# --- the tool ---------------------------------------------------------------------------------


@pytest.fixture
def running_job(tmp_path, monkeypatch):
    """A job folder that looks running, with a stand-in for the runner answering requests."""
    monkeypatch.setattr(srv, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(srv, "_job_states", {})
    monkeypatch.setattr(srv, "_jobs", {})
    job_dir = tmp_path / "jobs" / "job1"
    job_dir.mkdir(parents=True)
    (job_dir / "state.json").write_text(json.dumps({"step": 1, "time": 0.0}))
    return job_dir


def _answer_as_runner(job_dir: Path, state: str, reason: str | None = None):
    """What the runner does on its next tick, done here on a thread."""
    import threading

    def answer():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for action in ("open", "close"):
                signal = job_dir / f"viewer_{action}.signal"
                if signal.exists():
                    request = signal.read_text(encoding="utf-8")
                    signal.unlink()
                    (job_dir / "viewer.json").write_text(
                        json.dumps({"state": state, "reason": reason, "request": request})
                    )
                    return
            time.sleep(0.01)

    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    return thread


def test_the_tool_reports_the_window_open_once_the_runner_says_so(running_job):
    _answer_as_runner(running_job, "open")

    result = srv.native_viewer("job1", "open")

    assert result["success"] is True
    assert result["state"] == "open"


def test_the_tool_passes_on_why_no_window_could_be_opened(running_job):
    _answer_as_runner(running_job, "unavailable", "no display on this machine")

    result = srv.native_viewer("job1", "open")

    assert result["success"] is False
    assert result["state"] == "unavailable"
    assert "no display" in result["error"]


def test_the_tool_closes_the_window(running_job):
    _answer_as_runner(running_job, "closed")

    result = srv.native_viewer("job1", "close")

    assert result["success"] is True
    assert result["state"] == "closed"


def test_the_tool_says_so_when_the_runner_does_not_answer(running_job, monkeypatch):
    monkeypatch.setattr(srv, "NATIVE_VIEWER_TIMEOUT", 0.2)

    result = srv.native_viewer("job1", "open")

    assert result["success"] is False
    assert "did not answer" in result["error"]
    assert not (running_job / "viewer_open.signal").exists()


def test_status_reads_the_last_answer_without_asking_for_anything(running_job):
    (running_job / "viewer.json").write_text(json.dumps({"state": "open", "request": "x"}))

    result = srv.native_viewer("job1", "status")

    assert result["success"] is True
    assert result["state"] == "open"
    assert not list(running_job.glob("viewer_*.signal"))


def test_status_before_any_request_is_closed(running_job):
    assert srv.native_viewer("job1", "status")["state"] == "closed"


def test_the_tool_refuses_a_job_that_is_not_running(running_job):
    (running_job / "completed.txt").write_text("completed at step 1")

    result = srv.native_viewer("job1", "open")

    assert result["success"] is False
    assert "not running" in result["error"]


def test_the_tool_refuses_an_unknown_job(running_job):
    result = srv.native_viewer("nope", "open")

    assert result["success"] is False
    assert "not found" in result["error"]


# --- a request must arrive whole ----------------------------------------------------------------
#
# The signal file used to be created and then filled. A runner that looked in between took an
# empty request, answered it, and the tool waited out its timeout for an answer to its own.


def test_the_runner_leaves_a_request_that_has_no_text_yet(sim):
    job_dir, model, data = sim
    launch = FakeLauncher()
    viewer = runner.NativeViewer(job_dir, model, data, launch=launch, display_ready=lambda: True)
    (job_dir / "viewer_open.signal").write_text("")

    viewer.poll()

    assert launch.calls == []
    assert not (job_dir / "viewer.json").exists()
    assert (job_dir / "viewer_open.signal").exists()

    (job_dir / "viewer_open.signal").write_text("abc")
    viewer.poll()

    assert _status(job_dir)["request"] == "abc"


def test_the_tools_request_is_whole_the_moment_it_appears(running_job, monkeypatch):
    """A slow disk: any file written in place stays empty for a while before its text lands."""
    monkeypatch.setattr(srv, "NATIVE_VIEWER_TIMEOUT", 1.0)
    write_text = Path.write_text

    def slow_write_text(self, data, *args, **kwargs):
        if self.name.startswith("viewer_") and self.suffix in (".signal", ".tmp"):
            self.touch()
            time.sleep(0.1)
        return write_text(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", slow_write_text)
    _answer_as_runner(running_job, "closed")

    result = srv.native_viewer("job1", "close")

    assert result["success"] is True
    assert result["state"] == "closed"
