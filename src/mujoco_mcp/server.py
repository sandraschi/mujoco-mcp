import asyncio
import base64
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Literal

import httpx
import mcp.types as mcp_types
from fastmcp import Context, FastMCP
from mcp.shared.exceptions import NoBackChannelError

from .model_fetch import ModelFetchError, fetch_model, safe_model_name
from .responses import error_response, ok_response
from .rl_trainer import REWARD_CHOICES, resolve_reward
from .state_machine import (
    SimJob,
    SimState,
    transition_crashed,
    transition_model_loaded,
    transition_running,
    transition_starting,
    transition_stopped,
    transition_stopping,
)

logger = logging.getLogger(__name__)

VERSION = "0.4.0"

mcp = FastMCP("mujoco-mcp", version=VERSION)

# MCP tool annotations (wire names). "readonly" was never a field: no tool carried a hint.
_READ_ONLY = {"readOnlyHint": True}
_MUTATING = {"readOnlyHint": False, "destructiveHint": False}
_DESTRUCTIVE = {"readOnlyHint": False, "destructiveHint": True}
_OLLAMA_MODEL = os.environ.get("MUJOCO_MCP_OLLAMA_MODEL", "llama3.2:3b")

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _data_root() -> Path:
    """Where models and jobs live: the repo, or app data for the packaged desktop backend.

    The packaged backend unpacks itself to a new temp folder at every start.
    """
    if getattr(sys, "frozen", False):
        return Path(os.environ["LOCALAPPDATA"]) / "com.sandraschi.mujoco-mcp"
    return REPO_ROOT


DATA_ROOT = _data_root()
MODEL_DIR = DATA_ROOT / "models"
JOBS_DIR = DATA_ROOT / "jobs"
DEPOT_FILE = MODEL_DIR / ".depot" / "registry.json"

MODEL_DIR.mkdir(parents=True, exist_ok=True)
JOBS_DIR.mkdir(parents=True, exist_ok=True)
DEPOT_FILE.parent.mkdir(parents=True, exist_ok=True)

_jobs: dict[str, Any] = {}  # job_id -> raw dict (legacy, will migrate to SimJob)
_job_states: dict[str, "SimJob"] = {}  # job_id -> state machine instance


def _load_depot() -> dict:
    if DEPOT_FILE.exists():
        return json.loads(DEPOT_FILE.read_text())
    return {}


def _save_depot(depot: dict):
    DEPOT_FILE.write_text(json.dumps(depot, indent=2))


def _error_response(error: str, error_type: str = "general", **kwargs) -> dict:
    """Auto-logging error response - traceback logged before returning to caller."""
    logger.exception("Tool error: %s [%s]", error, error_type)
    return error_response(error, error_type=error_type, **kwargs)


def _parse_mjcf(path: str) -> dict:
    tree = ET.parse(path)
    root = tree.getroot()

    joints = [j.get("name", "") for j in root.iter("joint") if j.get("name")]
    bodies = [b.get("name", "") for b in root.iter("body") if b.get("name")]

    actuators = []
    for act in root.iter("actuator"):
        for child in act:
            name = child.get("name", "")
            if name:
                actuators.append(name)

    return {
        "joint_count": len(joints),
        "body_count": len(bodies),
        "actuator_count": len(actuators),
    }


@mcp.tool(annotations=_READ_ONLY)
def sim_status() -> dict:
    """Health check: mujoco importable, model dirs exist, active jobs.

    ## Return Format
    {"success": bool, "message": str, "mujoco_available": bool, "mujoco_version": str|None, "model_dir_exists": bool, "models_in_depot": int, "active_jobs": int, "job_states": dict, "jobs_dir_exists": bool}

    ## Examples
    sim_status()
    """

    mj_version = None
    try:
        import mujoco

        mj_version = getattr(mujoco, "__version__", None) or getattr(mujoco, "version", None)
    except ImportError:
        pass

    depot_count = len(_load_depot())
    active = sum(1 for j in _job_states.values() if j.state == SimState.RUNNING)
    return {
        "success": True,
        "message": f"MuJoCo {'available' if mj_version else 'not available'} — {depot_count} models, {active} active jobs.",
        "mujoco_available": mj_version is not None,
        "mujoco_version": mj_version,
        "model_dir_exists": MODEL_DIR.exists(),
        "models_in_depot": depot_count,
        "active_jobs": active,
        "job_states": {
            s.value: sum(1 for j in _job_states.values() if j.state == s) for s in SimState
        },
        "jobs_dir_exists": JOBS_DIR.exists(),
    }


@mcp.tool(annotations=_MUTATING)
def load_model(uri: str, name: str) -> dict:
    """Load an MJCF/XML model into the simulation depot.

    The file is fetched together with everything it references (``<include>`` files, meshes,
    textures, height fields), stored under ``models/<name>/`` and compiled. A model that does
    not compile is not registered. ``name`` may contain letters, digits, ``_``, ``-`` and ``.``.

    ## Return Format
    {"success": bool, "name": str, "path": str, "files": int, "validated": bool, "joint_count": int, "body_count": int, "actuator_count": int}

    ## Examples
    load_model(uri="https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main/unitree_h1/scene.xml", name="h1")
    load_model(uri="models/pendulum.xml", name="pendulum")
    """
    return _register_model(uri, name)


def _register_model(uri: str, name: str) -> dict:
    """Fetch a model with its includes and assets, compile it, and add it to the depot."""
    try:
        fetched = fetch_model(uri, name, MODEL_DIR)
    except ModelFetchError as e:
        return {"success": False, "error": str(e)}
    depot = _load_depot()
    depot[name] = {
        "uri": uri,
        "path": fetched["path"],
        "metadata": fetched["metadata"],
        "validated": fetched["validated"],
    }
    _save_depot(depot)
    return {
        "success": True,
        "name": name,
        "path": fetched["path"],
        "files": len(fetched["files"]),
        "validated": fetched["validated"],
        **fetched["metadata"],
    }


@mcp.tool(annotations=_MUTATING)
def start_sim(
    model_name: str, headless: bool = True, render: bool = False, speed: float = 1.0
) -> dict:
    """Start a simulation in a background process.

    The sim is paced against the wall clock: ``speed`` is sim seconds per real second
    (1.0 = real time, 0 = as fast as possible). With ``render=True`` the newest 200 offscreen
    frames are kept.

    ## Return Format
    {"success": bool, "message": str, "job_id": str, "model_name": str, "headless": bool, "render": bool, "state": str}

    ## Examples
    start_sim(model_name="pendulum")
    start_sim(model_name="humanoid", headless=True, render=True)
    """
    depot = _load_depot()
    if model_name not in depot:
        return {"success": False, "error": f"Model '{model_name}' not found in depot"}

    runner = Path(__file__).parent / "_sim_runner.py"
    if not runner.exists():
        return {"success": False, "error": f"Sim runner not found at {runner}"}

    job_id = uuid.uuid4().hex[:8]
    job = SimJob(job_id=job_id, model_name=model_name, headless=headless, render=render)

    # IDLE → MODEL_LOADED
    transition_model_loaded(job, model_name)

    cmd = [
        sys.executable,
        str(runner),
        "--model-path",
        depot[model_name]["path"],
        "--job-id",
        job_id,
        "--jobs-dir",
        str(JOBS_DIR),
    ]
    cmd += ["--speed", str(speed)]
    if headless:
        cmd.append("--headless")
    if render:
        cmd.append("--render")

    # Log to file, never PIPE: undrained pipes fill the 64 KB buffer and
    # freeze the runner once it gets chatty (e.g. per-frame render errors).
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    log_path = job_dir / "runner.log"
    log_fh = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - owned by child
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)

    # MODEL_LOADED → STARTING
    transition_starting(job, proc, headless, render)
    _job_states[job_id] = job
    _jobs[job_id] = {
        "process": proc,
        "model_name": model_name,
        "headless": headless,
        "render": render,
        "started_at": time.time(),
    }

    for _ in range(100):
        if (JOBS_DIR / job_id / "metadata.json").exists():
            transition_running(job)
            break
        if proc.poll() is not None:
            transition_crashed(
                job,
                f"Process exited immediately (code {proc.returncode})",
                proc.returncode,
            )
            break
        time.sleep(0.1)

    return {
        "success": job.state != SimState.CRASHED,
        "message": f"Simulation {job.state.value}."
        if job.state != SimState.CRASHED
        else f"Simulation crashed: {job.error_message}",
        "job_id": job_id,
        "model_name": model_name,
        "headless": headless,
        "render": render,
        "state": job.state.value,
    }


# A live runner rewrites state.json every few steps; older than this and it is gone.
_HEARTBEAT_SECONDS = 3.0


def _disk_job_state(job_dir: Path) -> str:
    """State of a job this process did not start, read from its folder."""
    if (job_dir / "error.txt").exists():
        return "crashed"
    if (job_dir / "completed.txt").exists():
        return "stopped"
    state_path = job_dir / "state.json"
    try:
        age = time.time() - state_path.stat().st_mtime
    except OSError:
        return "dead"
    return "running" if age < _HEARTBEAT_SECONDS else "dead"


_STATE_READ_TRIES = 10
_STATE_READ_PAUSE = 0.02


class StateUnreadable(Exception):
    """A job's JSON file is there but could not be read, after several tries."""


def _read_state(job_dir: Path, name: str = "state.json") -> dict | None:
    """A job's latest state (or its file ``name``), or None when it has written none yet.

    The writers replace these files by rename. On Windows an open that lands on that instant
    is refused, and a file from an older runner can be caught half-written; both pass within
    milliseconds, so the read is tried again before giving up.
    """
    path = job_dir / name
    for _ in range(_STATE_READ_TRIES):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (PermissionError, json.JSONDecodeError):
            time.sleep(_STATE_READ_PAUSE)
    raise StateUnreadable(f"{path} could not be read")


def _read_state_or_empty(job_dir: Path) -> dict:
    try:
        return _read_state(job_dir) or {}
    except StateUnreadable:
        return {}


def _stop_orphan(job_id: str) -> dict:
    """Stop a runner started by an earlier server process: it polls for stop.signal itself."""
    job_dir = JOBS_DIR / job_id
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id or "") or not job_dir.is_dir():
        return {"success": False, "error": f"Job '{job_id}' not found"}
    if _disk_job_state(job_dir) == "running":
        (job_dir / "stop.signal").touch()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (job_dir / "completed.txt").exists():
            time.sleep(0.05)
    state = _disk_job_state(job_dir)
    return {
        "success": state != "running",
        "message": f"Job {job_id}: {state}.",
        "job_id": job_id,
        "state": state,
        "error": "Runner did not stop within 5 s" if state == "running" else None,
    }


@mcp.tool(annotations=_MUTATING)
def stop_sim(job_id: str) -> dict:
    """Stop a running simulation by job_id.

    ## Return Format
    {"success": bool, "message": str, "job_id": str, "state": str, "error": str|None}

    ## Examples
    stop_sim(job_id="abc12345")
    """
    job = _job_states.get(job_id)
    if not job:
        return _stop_orphan(job_id)

    job_dir = JOBS_DIR / job_id
    (job_dir / "stop.signal").touch()

    if job.state == SimState.RUNNING:
        transition_stopping(job)

    proc = _jobs.get(job_id, {}).get("process")
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
            transition_stopped(job, proc.returncode)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            transition_crashed(job, "Killed after stop timeout", proc.returncode)
    else:
        exit_code = proc.poll() if proc else None
        transition_stopped(job, exit_code)

    return {
        "success": True,
        "message": f"Job {job_id}: {job.state.value}.",
        "job_id": job_id,
        "state": job.state.value,
        "error": job.error_message,
    }


@mcp.tool(annotations=_READ_ONLY)
def get_state(job_id: str) -> dict:
    """Get current simulation state: qpos, qvel, sensor readings, time.

    ## Return Format
    {"success": bool, "job_id": str, ...state_fields}

    ## Examples
    get_state(job_id="abc12345")
    """
    try:
        state = _read_state(JOBS_DIR / job_id)
    except StateUnreadable:
        return {
            "success": False,
            "error": f"The state of job '{job_id}' could not be read just now; try again",
        }
    if state is None:
        return {"success": False, "error": f"No state data for job '{job_id}'"}
    return {"success": True, "job_id": job_id, **state}


@mcp.tool(annotations=_MUTATING)
def apply_control(job_id: str, ctrl: dict) -> dict:
    """Apply actuator controls.

    ## Return Format
    {"success": bool, "job_id": str, "applied": list}

    ## Examples
    apply_control(job_id="abc12345", ctrl={"hip_joint": 0.5, "knee_joint": -0.3})
    """
    job_dir = JOBS_DIR / job_id
    if not job_dir.exists():
        return {"success": False, "error": f"Job '{job_id}' not found"}

    (job_dir / "control.json").write_text(json.dumps(ctrl))
    return {"success": True, "job_id": job_id, "applied": list(ctrl.keys())}


@mcp.tool(annotations=_READ_ONLY)
def list_models() -> dict:
    """List all loaded models in the depot with metadata.

    ## Return Format
    {"success": bool, "message": str, "models": dict, "count": int}

    ## Examples
    list_models()
    """
    depot = _load_depot()
    return {
        "success": True,
        "message": f"{len(depot)} models in depot.",
        "models": depot,
        "count": len(depot),
    }


@mcp.tool(annotations=_READ_ONLY)
def list_props() -> dict:
    """List the props that compose_scene can put into a scene, with their parameters.

    Props are simple parametric objects: box, ball, cylinder, capsule, ramp, stairs, table,
    wall, hurdle. ``prop_item`` and ``model_item`` describe what an item of a scene may say.

    ## Return Format
    {"success": bool, "props": {name: {"description": str, "fixed": bool, "mass": float,
     "rgba": list, "params": {param: {"default": any, "description": str}}}},
     "prop_item": dict, "model_item": dict}

    ## Examples
    list_props()
    """
    from . import scene_compose

    return ok_response(**scene_compose.catalogue())


@mcp.tool(annotations=_MUTATING)
def compose_scene(name: str, items: list[dict], base: str = "empty") -> dict:
    """Build a new model from a base scene plus props and depot robots, and store it.

    A running simulation cannot take new objects, so this makes a new depot model that
    ``start_sim`` can run. ``base`` is ``"empty"`` (floor, light, sky) or the name of a depot
    model, which keeps its own floor. Each item is a prop or a depot model:

    - ``{"prop": "stairs", "pos": [1, 0, 0], "yaw": 90, "steps": 6}``. See list_props for
      the props and their parameters. Common to all: ``name``, ``pos``, ``yaw`` (degrees),
      ``fixed``, ``mass``, ``rgba``.
    - ``{"model": "unitree_go2", "name": "dog", "pos": [0, 0, 0], "yaw": 0}``. The robot's
      bodies, joints and actuators are prefixed with its name (``dog_FL_hip``). Its own floor,
      lights and sky are left out. The same model may be used more than once.

    ``pos`` is where the centre of a prop's underside goes, so z = 0 stands it on the floor.
    For a robot it is an offset from where its own file places it. A model has one set of
    physics options (timestep, friction cone, solver): an empty scene takes those of its first
    robot, a depot base keeps its own. ``physics_from`` says which, and ``notes`` names every
    robot whose own options differ and were not carried over. An existing model of the same
    name is replaced.

    ## Return Format
    {"success": bool, "name": str, "path": str, "items": list, "physics_from": str,
     "notes": list[str], "files": int,
     "joint_count": int, "body_count": int, "actuator_count": int}

    ## Examples
    compose_scene(name="yard", items=[{"model": "unitree_go2"}, {"prop": "stairs", "pos": [1.5, 0, 0]}])
    compose_scene(name="pile", items=[{"prop": "box", "pos": [0, 0, 0.2 * i]} for i in range(5)])
    """
    from . import scene_compose

    try:
        safe_model_name(name)
    except ModelFetchError as e:
        return error_response(str(e), error_type="invalid_name")
    depot = _load_depot()

    def model_path(model: str) -> Path | None:
        entry = depot.get(model)
        return Path(entry["path"]) if entry else None

    stage = MODEL_DIR / f".compose-{uuid.uuid4().hex[:8]}"
    try:
        built = scene_compose.compose(stage, items, base, model_path)
        result = _register_model(str(stage / "scene.xml"), name)
    except scene_compose.SceneError as e:
        return error_response(str(e), error_type="scene_error")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    if not result.get("success"):
        return result

    depot = _load_depot()
    depot[name]["uri"] = f"composed:{name}"
    depot[name]["composition"] = {"base": base, "items": items}
    _save_depot(depot)
    return {**result, **built}


@mcp.tool(annotations=_READ_ONLY)
def list_jobs() -> dict:
    """List active and completed simulation jobs with state machine info.

    ## Return Format
    {"success": bool, "active": list, "completed": list, "total": int}

    ## Examples
    list_jobs()
    """
    active = []
    completed = []

    for _jid, job in list(_job_states.items()):
        d = job.info()
        if job.state in (
            SimState.RUNNING,
            SimState.STARTING,
            SimState.STOPPING,
            SimState.MODEL_LOADED,
        ):
            active.append(d)
        else:
            completed.append(d)

    for job_dir in sorted(JOBS_DIR.iterdir()):
        if not job_dir.is_dir() or job_dir.name in _job_states:
            continue
        meta_path = job_dir / "metadata.json"
        if meta_path.exists():
            # Started by an earlier server process (the job table is in memory).
            try:
                meta = json.loads(meta_path.read_text())
            except (json.JSONDecodeError, OSError):
                meta = {}
            model_path = Path(meta.get("model_path", ""))
            # Depot layout is models/<name>/<file>; older entries are models/<name>.xml.
            model_name = (
                model_path.parent.name if model_path.parent.parent == MODEL_DIR else model_path.stem
            )
            state = _disk_job_state(job_dir)
            entry = {
                "job_id": job_dir.name,
                "model_name": model_name,
                "state": state,
                "completed": (job_dir / "completed.txt").exists(),
            }
            (active if state == "running" else completed).append(entry)

    return {
        "success": True,
        "active": active,
        "completed": completed,
        "total": len(active) + len(completed),
    }


@mcp.tool(annotations=_READ_ONLY)
def export_frame(job_id: str) -> dict:
    """Export the most recent render frame as base64 PNG.

    ## Return Format
    {"success": bool, "job_id": str, "frame_base64": str, "frame_count": int, "latest_frame": str}

    ## Examples
    export_frame(job_id="abc12345")
    """
    frame_dir = JOBS_DIR / job_id / "frames"
    if not frame_dir or not frame_dir.exists():
        return {
            "success": False,
            "error": "No frames directory. Start sim with render=True for offscreen rendering.",
        }

    frames = sorted(frame_dir.glob("*.png"))
    if not frames:
        return {"success": False, "error": "No frames captured yet."}

    png_bytes = frames[-1].read_bytes()
    b64 = base64.b64encode(png_bytes).decode()

    return {
        "success": True,
        "job_id": job_id,
        "frame_base64": b64,
        "frame_count": len(frames),
        "latest_frame": frames[-1].name,
    }


NATIVE_VIEWER_TIMEOUT = 10.0


@mcp.tool(annotations=_MUTATING)
def native_viewer(job_id: str, action: Literal["open", "close", "status"] = "open") -> dict:
    """Open, close or check MuJoCo's own desktop viewer window on a running sim.

    The window opens on the machine the server runs on, inside the simulation's process, and
    shows what the web 3D viewer cannot: MuJoCo's own rendering, contacts, joints, tendons
    and the built-in UI panels. It is a live view of the running sim: dragging a body in it
    perturbs that sim. Its Pause and Run buttons are inactive (the sim is stepped by the
    runner, not the window), and closing the window by hand does not stop the sim.

    ``open`` and ``close`` wait for the simulation to answer. On a machine without a display
    or OpenGL, ``open`` fails with state ``unavailable`` and the sim keeps running.
    ``status`` reads the last answer and asks for nothing.

    ## Return Format
    {"success": bool, "job_id": str, "state": "open" | "closed" | "unavailable",
     "message": str, "error": str (failures only)}

    ## Examples
    native_viewer(job_id="abc12345")
    native_viewer(job_id="abc12345", action="close")
    native_viewer(job_id="abc12345", action="status")
    """
    job_dir = JOBS_DIR / job_id
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id or "") or not job_dir.is_dir():
        return error_response(
            f"Job '{job_id}' not found", error_type="job_not_found", job_id=job_id
        )
    status_path = job_dir / "viewer.json"

    def read_status() -> dict:
        try:
            return json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"state": "closed", "reason": None, "request": None}

    job_state = _disk_job_state(job_dir)
    if action == "status":
        status = read_status()
        # A runner that has ended cannot still be showing a window.
        state = status["state"] if job_state == "running" or status["state"] != "open" else "closed"
        return ok_response(job_id=job_id, state=state, message=status.get("reason") or state)

    if job_state != "running":
        return error_response(
            f"Job '{job_id}' is not running ({job_state}); a viewer needs a running sim",
            error_type="job_not_running",
            job_id=job_id,
        )

    request = uuid.uuid4().hex[:12]
    signal = job_dir / f"viewer_{action}.signal"
    # Written beside it and renamed: the runner must never find the file before its text.
    pending = signal.with_name(f"{signal.name}.{request}.tmp")
    pending.write_text(request, encoding="utf-8")
    os.replace(pending, signal)
    deadline = time.monotonic() + NATIVE_VIEWER_TIMEOUT
    while time.monotonic() < deadline:
        status = read_status()
        if status.get("request") == request:
            break
        time.sleep(0.05)
    else:
        signal.unlink(missing_ok=True)
        return error_response(
            f"The simulation did not answer the viewer request within {NATIVE_VIEWER_TIMEOUT:g} s",
            error_type="viewer_timeout",
            job_id=job_id,
        )

    state = status["state"]
    if (action == "open") != (state == "open"):
        return error_response(
            status.get("reason") or f"viewer is {state}",
            error_type="viewer_unavailable",
            job_id=job_id,
            state=state,
        )
    message = (
        "MuJoCo viewer window is open on the server's machine."
        if state == "open"
        else "MuJoCo viewer window is closed."
    )
    return ok_response(job_id=job_id, state=state, message=message)


# ---------------------------------------------------------------------------
# AI workflow helpers
# ---------------------------------------------------------------------------


def _job_dir_for(job_id: str) -> Path:
    return JOBS_DIR / job_id


def _extract_json(text: str) -> dict | None:
    for m in re.finditer(r"\{[^{}]*\}", text):
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            continue
    return None


class LlmUnavailable(RuntimeError):
    """Neither the client nor the local Ollama model answered."""


def _ollama_generate(prompt: str) -> str:
    resp = httpx.post(
        "http://127.0.0.1:11434/api/generate",
        json={"model": _OLLAMA_MODEL, "prompt": prompt, "stream": False},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json().get("response", "")


def _sampling_request(prompt: str) -> mcp_types.CreateMessageRequest:
    message = mcp_types.SamplingMessage(
        role="user", content=mcp_types.TextContent(type="text", text=prompt)
    )
    return mcp_types.CreateMessageRequest(
        params=mcp_types.CreateMessageRequestParams(messages=[message], max_tokens=2000)
    )


async def _client_sample(ctx: Any, prompt: str) -> str | mcp_types.InputRequiredResult:
    """Ask the client's model. FastMCP 4 has no ``ctx.sample`` (sampling is deprecated, SEP-2577).

    A connection on an older protocol is asked through the session. The 2026-07-28 protocol has
    no back-channel (SEP-2322): there the question is returned as an input request, the client
    calls the tool again with the answer, and the answer is read from ``ctx.input_responses``.
    """
    answered = (getattr(ctx, "input_responses", None) or {}).get("llm")
    if answered is not None:
        text = getattr(getattr(answered, "content", None), "text", None)
        if not text:
            raise LlmUnavailable("the client returned no text")
        return text
    session = ctx.session
    wanted = mcp_types.ClientCapabilities(sampling=mcp_types.SamplingCapability())
    if not session.check_client_capability(wanted):
        raise LlmUnavailable("the client does not offer sampling")
    request = _sampling_request(prompt)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = await session.create_message(request.params.messages, max_tokens=2000)
    except NoBackChannelError:
        return mcp_types.InputRequiredResult(input_requests={"llm": request})
    text = getattr(result.content, "text", None)
    if not text:
        raise LlmUnavailable("the client returned no text")
    return text


async def _ask_llm(ctx: Any, prompt: str) -> tuple[str, bool] | mcp_types.InputRequiredResult:
    """(answer, came from the client's model), or the question for the client to answer and
    send back.

    Local Ollama answers first: it works with every client. The client's model is borrowed only
    when Ollama is down, because a client may offer sampling and still never answer an input
    request (Claude Desktop did not when probed on 2026-08-02).
    """
    if ctx is not None and (getattr(ctx, "input_responses", None) or {}).get("llm") is not None:
        answer = await _client_sample(ctx, prompt)  # second round: the client answered
        return answer if isinstance(answer, mcp_types.InputRequiredResult) else (answer, True)
    try:
        return await asyncio.to_thread(_ollama_generate, prompt), False
    except Exception as e:  # noqa: BLE001 - any Ollama failure means: try the client's model
        ollama_error = str(e)
    if ctx is None:
        raise LlmUnavailable(f"Ollama: {ollama_error}; no client session")
    try:
        answer = await _client_sample(ctx, prompt)
    except Exception as e:  # noqa: BLE001 - reported to the caller as one failure
        raise LlmUnavailable(f"Ollama: {ollama_error}; client sampling: {e}") from e
    return answer if isinstance(answer, mcp_types.InputRequiredResult) else (answer, True)


def _extract_json_array(text: str) -> list:
    for m in re.finditer(r"\[.*?\]", text, re.DOTALL):
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            continue
    return []


# ---------------------------------------------------------------------------
# AI workflow tools (10-14)
# ---------------------------------------------------------------------------


@mcp.tool(annotations=_MUTATING)
async def agentic_sim_workflow(goal: str, ctx: Context) -> dict | mcp_types.InputRequiredResult:
    """Execute an autonomous multi-step simulation workflow using the host LLM.

    The LLM plans a sequence of tool calls (start_sim, get_state, apply_control,
    etc.) to achieve the described goal. Asks the client's model when the client offers
    sampling, otherwise the local Ollama model.

    ## Return Format
    {"success": bool, "message": str, "plan_and_result": str, "sampling_used": bool}

    ## Examples
    agentic_sim_workflow(goal="Load the Unitree H1 model and start a sim")
    agentic_sim_workflow(goal="Start a sim, apply some torques, then check the state")
    """
    tools_desc = """
Available tools (invoke with JSON):
- sim_status() - health check
- load_model(uri, name) - download MJCF model
- start_sim(model_name, headless, render) - launch sim, returns job_id
- stop_sim(job_id) - stop sim
- get_state(job_id) - read joint positions/velocities
- apply_control(job_id, ctrl) - set actuator controls
- list_models() - show depot models
- list_jobs() - show active/completed jobs
- export_frame(job_id) - get render frame as base64 PNG
- natural_language_control(prompt, job_id, ctx) - NL to actuator values
- analyze_sim_state(job_id, ctx) - describe robot posture
- analyze_sim_logs(job_id, ctx) - diagnose sim issues
- discover_model(description, ctx) - find + load MJCF from GitHub
"""
    prompt = f"""You are a robotics simulation engineer. Your goal: {goal}

{tools_desc}

Plan and execute the steps. Show your reasoning before each tool call.
After completion, summarize what happened and any observations."""

    try:
        asked = await _ask_llm(ctx, prompt)
    except LlmUnavailable as e:
        return {"success": False, "message": f"LLM unavailable: {e}"}
    if isinstance(asked, mcp_types.InputRequiredResult):
        return asked
    text, sampled = asked
    return {
        "success": True,
        "message": "Workflow completed." if sampled else "Workflow completed (Ollama).",
        "plan_and_result": text.strip(),
        "sampling_used": sampled,
    }


@mcp.tool(annotations=_MUTATING)
async def natural_language_control(
    prompt: str, job_id: str, ctx: Context
) -> dict | mcp_types.InputRequiredResult:
    """Convert a natural language command to actuator control values for a running sim.

    Reads the job's metadata.json for actuator names and state.json for current
    values, then asks the LLM to produce actuator values that fulfill the user's
    intent. Writes the result to the job's control.json.

    ## Return Format
    {"success": bool, "message": str, "controls": dict, "source": str}

    ## Examples
    natural_language_control(prompt="bend the right knee 30 degrees", job_id="abc12345")
    natural_language_control(prompt="stand up straight", job_id="abc12345")
    """
    job_dir = _job_dir_for(job_id)
    meta_path = job_dir / "metadata.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    state = _read_state_or_empty(job_dir)

    nl_prompt = f"""You are a robot control engineer. The robot has these actuators:
{json.dumps(meta.get("actuator_names", []), indent=2)}

Current state:
{json.dumps(state, indent=2)}

The user says: "{prompt}"

Respond with ONLY a JSON object mapping actuator names to float values.
If an actuator is not relevant, omit it (it keeps its current value).
Example: {{"hip_joint": 0.5, "knee_joint": -0.3}}"""

    try:
        asked = await _ask_llm(ctx, nl_prompt)
    except LlmUnavailable as e:
        return {"success": False, "message": f"LLM unavailable: {e}"}
    if isinstance(asked, mcp_types.InputRequiredResult):
        return asked
    text, sampling_used = asked

    ctrl = _extract_json(text)
    if not ctrl:
        return {
            "success": False,
            "message": "Could not parse LLM output as actuator commands.",
            "raw_llm_output": text,
        }

    if job_dir.exists():
        (job_dir / "control.json").write_text(json.dumps(ctrl))

    return {
        "success": True,
        "message": f"Generated {len(ctrl)} actuator commands.",
        "controls": ctrl,
        "source": "sampling" if sampling_used else "ollama",
    }


@mcp.tool(annotations=_READ_ONLY)
async def analyze_sim_state(job_id: str, ctx: Context) -> dict | mcp_types.InputRequiredResult:
    """Read the current sim state and produce a natural-language analysis of what the robot is doing.

    Analyzes joint positions, velocities, contacts, and sensor readings to
    describe the robot's behaviour (standing, walking, falling, etc.).

    ## Return Format
    {"success": bool, "message": str, "analysis": str, "sampling_used": bool}

    ## Examples
    analyze_sim_state(job_id="abc12345")
    """
    job_dir = _job_dir_for(job_id)
    meta_path = job_dir / "metadata.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    state = _read_state_or_empty(job_dir)

    if not state:
        return {"success": False, "message": f"No state data found for job {job_id}."}

    analyze_prompt = f"""You are a robotics analyst. Given this robot metadata and state, describe what the robot is doing.

Metadata:
{json.dumps(meta, indent=2)}

State:
{json.dumps(state, indent=2)}

Describe in plain English:
1. What is the robot's posture/stance?
2. Is it stable or falling?
3. What are the key joint angles telling you?
4. Any anomalies or interesting observations?"""

    try:
        asked = await _ask_llm(ctx, analyze_prompt)
    except LlmUnavailable as e:
        return {"success": False, "message": f"LLM unavailable: {e}"}
    if isinstance(asked, mcp_types.InputRequiredResult):
        return asked
    text, sampled = asked
    return {
        "success": True,
        "message": "State analyzed." if sampled else "State analyzed (Ollama).",
        "analysis": text.strip(),
        "sampling_used": sampled,
    }


@mcp.tool(annotations=_READ_ONLY)
async def analyze_sim_logs(job_id: str, ctx: Context) -> dict | mcp_types.InputRequiredResult:
    """Read the sim stderr log and ask the LLM for root-cause analysis.

    Checks for error.txt and reads stderr from the process if still tracked.
    Useful after a sim crash or unexpected behaviour.

    ## Return Format
    {"success": bool, "message": str, "analysis": str, "sampling_used": bool}

    ## Examples
    analyze_sim_logs(job_id="abc12345")
    """
    job_dir = _job_dir_for(job_id)
    error_path = job_dir / "error.txt"
    error_text = ""
    if error_path.exists():
        error_text = error_path.read_text()

    stderr_text = ""
    log_path = JOBS_DIR / job_id / "runner.log"
    if log_path.exists():
        stderr_text = log_path.read_text(encoding="utf-8", errors="replace")

    log_sources = []
    if error_text:
        log_sources.append(f"=== error.txt ===\n{error_text}")
    if stderr_text:
        log_sources.append(f"=== stderr ===\n{stderr_text[-2000:]}")
    if not log_sources:
        completed = (job_dir / "completed.txt").exists()
        return {
            "success": True,
            "message": "No errors in log output.",
            "analysis": f"Job {job_id}: {'completed normally' if completed else 'still running or unknown'}. No error logs found.",
        }

    combined = "\n\n".join(log_sources)

    log_prompt = f"""You are a robotics debug engineer. Given these simulation logs, diagnose any issues.

Job id: {job_id}

{combined}

Provide:
1. What went wrong (or is everything OK)?
2. Root cause hypotheses
3. Specific suggestions to fix or improve"""

    try:
        asked = await _ask_llm(ctx, log_prompt)
    except LlmUnavailable as e:
        return {"success": False, "message": f"LLM unavailable: {e}"}
    if isinstance(asked, mcp_types.InputRequiredResult):
        return asked
    text, sampled = asked
    return {
        "success": True,
        "message": "Logs analyzed." if sampled else "Logs analyzed (Ollama).",
        "analysis": text.strip(),
        "sampling_used": sampled,
    }


@mcp.tool(annotations=_MUTATING)
async def discover_model(description: str, ctx: Context) -> dict | mcp_types.InputRequiredResult:
    """Search for and download a MuJoCo MJCF/XML model from GitHub given a natural-language description.

    The LLM generates candidate GitHub raw URLs based on known open-source robot
    repos, then the tool attempts to download and validate each URL. Valid MJCFs
    are loaded into the depot via load_model's logic.

    ## Return Format
    {"success": bool, "message": str, "models_loaded": list, "urls_tried": list}

    ## Examples
    discover_model(description="Unitree H1 humanoid MuJoCo model")
    discover_model(description="Boston Dynamics Spot MJCF")
    """
    prompt = f"""Given this description: "{description}"

Suggest up to 4 GitHub raw URLs that might contain a MuJoCo MJCF/XML model file matching this description.
Focus on known open-source robot repos (Unitree, Google DeepMind, Boston Dynamics research, etc.).
Return ONLY a JSON array of URLs, nothing else.
Example: ["https://raw.githubusercontent.com/unitreerobotics/unitree_mujoco/main/data/h1.xml"]"""

    try:
        asked = await _ask_llm(ctx, prompt)
    except LlmUnavailable:
        return {"success": False, "message": "LLM unavailable for model discovery."}
    if isinstance(asked, mcp_types.InputRequiredResult):
        return asked
    text, _ = asked
    urls = _extract_json_array(text)

    if not urls:
        return {
            "success": False,
            "message": "Could not generate model URLs from description.",
        }

    loaded = []
    for url in urls[:4]:
        stem = str(url).rstrip("/").split("/")[-1].rsplit(".", 1)[0]
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", stem).strip("._-") or "model"
        if name == "scene":  # Menagerie layout: <robot>/scene.xml
            parent = str(url).rstrip("/").split("/")[-2]
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", parent).strip("._-") or name
        result = await asyncio.to_thread(_register_model, str(url), name)
        if result.get("success"):
            loaded.append({"url": url, **{k: v for k, v in result.items() if k != "success"}})
        else:
            logger.warning("Model from %s rejected: %s", url, result.get("error"))

    return {
        "success": len(loaded) > 0,
        "message": f"Loaded {len(loaded)}/{len(urls)} models."
        if loaded
        else "No models could be downloaded.",
        "models_loaded": loaded,
        "urls_tried": urls,
    }


# ---------------------------------------------------------------------------
# Trajectory tools
# ---------------------------------------------------------------------------

# Kept in step with _sim_runner.TRAJECTORY_SCHEMA_VERSION. A recording whose
# meta declares an unknown version is reported as unsupported, not guessed at.
TRAJECTORY_SCHEMA_VERSION = 1
_TRAJECTORY_START_TOLERANCE = 1e-6


@mcp.tool(annotations=_MUTATING)
def record_trajectory(job_id: str) -> dict:
    """Start recording a state trajectory for a running sim.

    Creates a record.signal in the job dir. On its next tick the sim runner
    writes ``trajectory.meta.json`` (schema_version, the model identity, and
    ``expected_start`` - the exact state recording begins at), then appends
    state snapshots to ``trajectory.jsonl`` until the sim stops. The first
    frame is ``expected_start`` itself, so the recording is provably anchored.

    ## Return Format
    {"success": bool, "job_id": str, "armed": bool, "message": str}

    ## Examples
    record_trajectory(job_id="abc12345")
    """
    job_dir = JOBS_DIR / job_id
    if not job_dir.is_dir():
        return error_response(
            f"Job '{job_id}' not found", error_type="job_not_found", job_id=job_id
        )
    signal = job_dir / "record.signal"
    if signal.exists():
        return ok_response(
            message="Recording is already armed; the runner starts it on its next tick.",
            job_id=job_id,
            armed=False,
        )
    signal.touch()
    return ok_response(
        message=(
            "Recording armed. The runner writes trajectory.meta.json and the first "
            "frame when it sees the signal."
        ),
        job_id=job_id,
        armed=True,
    )


def _load_trajectory_meta(job_dir: Path) -> dict | None:
    meta_path = job_dir / "trajectory.meta.json"
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return meta if isinstance(meta, dict) else None


def _trajectory_integrity(frames: list[dict], meta: dict | None) -> dict:
    """Check a recording against the start state it claims to be anchored to.

    Mirrors the Trajectory/expected_start binding used in ASPIRE's cap_harness:
    a recording that cannot prove where it started is not a usable artifact.
    """
    checks: dict[str, bool] = {}
    failures: list[str] = []

    def record(name: str, passed: bool) -> None:
        checks[name] = passed
        if not passed:
            failures.append(name)

    record("frames_present", bool(frames))
    record("meta_present", meta is not None)
    record(
        "schema_supported",
        bool(meta) and meta.get("schema_version") == TRAJECTORY_SCHEMA_VERSION,
    )

    nq = meta.get("nq") if meta else None
    nv = meta.get("nv") if meta else None
    shapes_ok = (
        nq is not None
        and nv is not None
        and all(
            len(frame.get("qpos", [])) == nq and len(frame.get("qvel", [])) == nv
            for frame in frames
        )
    )
    record("model_consistent", bool(frames) and shapes_ok)

    try:
        finite_ok = all(
            math.isfinite(value)
            for frame in frames
            for value in (*frame.get("qpos", []), *frame.get("qvel", []))
        )
    except TypeError:
        finite_ok = False
    record("values_finite", bool(frames) and finite_ok)

    times = [frame.get("time", 0.0) for frame in frames]
    record(
        "time_monotonic",
        bool(times) and all(b >= a for a, b in zip(times, times[1:], strict=False)),
    )

    expected = ((meta or {}).get("expected_start") or {}).get("qpos", [])
    first_qpos = frames[0].get("qpos", []) if frames else []
    record(
        "start_state_matches",
        bool(expected)
        and len(first_qpos) == len(expected)
        and all(
            abs(a - b) <= _TRAJECTORY_START_TOLERANCE
            for a, b in zip(first_qpos, expected, strict=False)
        ),
    )

    return {"ok": not failures, "checks": checks, "failures": failures}


@mcp.tool(annotations=_READ_ONLY)
def list_trajectories(job_id: str) -> dict:
    """Inspect the trajectory recording for a job, including its integrity.

    Reports frame count, time range and file size, plus an ``integrity`` block
    that checks the recording against ``trajectory.meta.json``: frames present,
    meta present, schema supported, consistent model dimensions, finite values,
    monotonic time, and whether the first frame still matches ``expected_start``.
    A recording that fails any check is reported with the failing names - it is
    not silently treated as usable.

    ## Return Format
    {"success": bool, "job_id": str | None, "has_trajectory": bool,
     "frame_count": int, "time_range": list, "file_size_bytes": int,
     "schema_version": int | None, "expected_start": dict | None,
     "integrity": {"ok": bool, "checks": dict, "failures": list}}

    ## Examples
    list_trajectories(job_id="abc12345")
    """
    job_dir = JOBS_DIR / job_id
    if not job_dir.is_dir():
        return error_response(
            f"Job '{job_id}' not found", error_type="job_not_found", job_id=job_id
        )

    traj_path = job_dir / "trajectory.jsonl"
    meta = _load_trajectory_meta(job_dir)
    if not traj_path.exists():
        return ok_response(
            job_id=job_id,
            has_trajectory=False,
            frame_count=0,
            time_range=[0, 0],
            file_size_bytes=0,
            schema_version=None,
            expected_start=None,
            integrity={
                "ok": False,
                "checks": {"trajectory_present": False},
                "failures": ["trajectory_present"],
            },
        )

    frames: list[dict] = []
    times: list[float] = []
    for line in traj_path.read_text(encoding="utf-8").strip().split("\n"):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        frames.append(obj)
        times.append(obj.get("time", 0))

    expected = (meta or {}).get("expected_start")
    return ok_response(
        job_id=job_id,
        has_trajectory=True,
        frame_count=len(frames),
        time_range=[min(times), max(times)] if times else [0, 0],
        file_size_bytes=traj_path.stat().st_size,
        schema_version=meta.get("schema_version") if meta else None,
        expected_start=(
            {
                "step": expected.get("step"),
                "time": expected.get("time"),
                "qpos_dims": len(expected.get("qpos", [])),
            }
            if isinstance(expected, dict)
            else None
        ),
        integrity=_trajectory_integrity(frames, meta),
    )


# ---------------------------------------------------------------------------
# Population Runner tools
# ---------------------------------------------------------------------------


# Parameters _sim_runner.apply_sweep understands (kept in step by tests/test_population.py).
SWEEP_PARAMS = ("gravity", "timestep", "damping", "friction", "wind", "density", "viscosity")


def _expand_sweeps(param_sweeps: list) -> list[dict]:
    """Turn ``[{"param", "values"}]`` into one ``{param: value}`` dict per variant.

    Values of the same parameter are pooled (the webapp sends one entry per value);
    different parameters are crossed.
    """
    pooled: dict[str, list] = {}
    for sweep in param_sweeps or []:
        values = sweep.get("values", [])
        pooled.setdefault(sweep.get("param", ""), []).extend(
            values if isinstance(values, list) else [values]
        )
    variants: list[dict] = [{}]
    for param, values in pooled.items():
        variants = [{**v, param: value} for v in variants for value in values]
    return variants


@mcp.tool(annotations=_MUTATING)
def run_population(
    model_name: str, param_sweeps: list, count: int = 5, duration: float = 10.0
) -> dict:
    """Launch parallel sims of one model, each with different physics parameters.

    Every value of a parameter is one variant; several parameters are crossed. Each job applies
    its variant to the compiled model, runs ``duration`` seconds of sim time as fast as it can,
    then completes. ``count`` caps how many variants are launched (and never exceeds the CPU
    count). Parameters: gravity (z, or [x, y, z]), timestep, damping (all dofs), friction
    (sliding, all geoms), wind ([x, y, z]), density, viscosity.

    ## Return Format
    {"success": bool, "jobs": [{"job_id", "model_name", "params", "pid"}], "count": int, "variants_total": int, "duration": float, "param_sweeps": list}

    ## Examples
    run_population(model_name="pendulum", param_sweeps=[{"param": "gravity", "values": [-9.81, -5.0, -1.0]}])
    run_population(model_name="ant", param_sweeps=[{"param": "friction", "values": [0.2, 1.0]}, {"param": "damping", "values": [0.1, 1.0]}], count=4, duration=5)
    """
    import multiprocessing

    runner = Path(__file__).parent / "_sim_runner.py"
    depot = _load_depot()
    if model_name not in depot:
        return {"success": False, "error": f"Model '{model_name}' not found"}
    variants = _expand_sweeps(param_sweeps)
    unknown = sorted({p for v in variants for p in v if p not in SWEEP_PARAMS})
    if unknown:
        return {
            "success": False,
            "error": f"Unknown sweep parameter(s) {unknown}. Supported: {list(SWEEP_PARAMS)}",
        }
    if duration <= 0:
        return {"success": False, "error": "duration must be positive (sim seconds)"}
    model_path = depot[model_name]["path"]
    launched = []
    limit = max(1, min(count, multiprocessing.cpu_count()))
    for i, sweep in enumerate(variants[:limit]):
        job_id = f"pop_{model_name}_{i}_{uuid.uuid4().hex[:4]}"
        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / "sweep.json").write_text(json.dumps(sweep))
        log_fh = open(job_dir / "runner.log", "w", encoding="utf-8")  # noqa: SIM115
        cmd = [
            sys.executable,
            str(runner),
            "--model-path",
            model_path,
            "--job-id",
            job_id,
            "--jobs-dir",
            str(JOBS_DIR),
            "--duration",
            str(duration),
            "--speed",
            "0",
        ]
        proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
        launched.append(
            {
                "job_id": job_id,
                "model_name": model_name,
                "params": sweep,
                "pid": proc.pid,
            }
        )
    return {
        "success": True,
        "jobs": launched,
        "count": len(launched),
        "variants_total": len(variants),
        "duration": duration,
        "param_sweeps": param_sweeps,
    }


@mcp.tool(annotations=_READ_ONLY)
def population_results(job_ids: list) -> dict:
    """Aggregate results from completed population sims.

    Reads each job's final state, error status, and any recorded trajectory
    metadata. Returns a comparison table.

    ## Return Format
    {"success": bool, "results": list, "total": int, "completed": int, "failed": int}

    ## Examples
    population_results(job_ids=["pop_pendulum_0_a1b2", "pop_pendulum_1_c3d4"])
    """
    results = []
    for jid in job_ids:
        job_dir = JOBS_DIR / jid
        if not job_dir.is_dir():
            results.append({"job_id": jid, "status": "not_found"})
            continue
        completed = (job_dir / "completed.txt").exists()
        error = (job_dir / "error.txt").exists()
        state = _read_state_or_empty(job_dir)
        sweep = {}
        sweep_path = job_dir / "sweep.json"
        if sweep_path.exists():
            sweep = json.loads(sweep_path.read_text())
        results.append(
            {
                "job_id": jid,
                # The runner writes completed.txt in a finally block, so check the error first.
                "status": "crashed" if error else ("completed" if completed else "running"),
                "final_state": state,
                "params": sweep,
            }
        )
    return {
        "success": True,
        "results": results,
        "total": len(results),
        "completed": sum(1 for r in results if r.get("status") == "completed"),
        "failed": sum(1 for r in results if r.get("status") == "crashed"),
    }


# ---------------------------------------------------------------------------
# RL Training tools
# ---------------------------------------------------------------------------


_RL_ALGORITHMS = ("PPO", "SAC")


def _rl_extras_missing() -> str | None:
    """Name the first missing RL dependency, or None when training can run."""
    import importlib.util

    for module in ("gymnasium", "stable_baselines3"):
        if importlib.util.find_spec(module) is None:
            return module
    return None


@mcp.tool(annotations=_MUTATING)
def train_policy(
    model_name: str,
    algorithm: str = "PPO",
    total_timesteps: int = 50000,
    reward: str = "auto",
) -> dict:
    """Start RL training (stable-baselines3) on a depot model as a background job.

    Returns at once with a ``job_id``; poll ``training_status(job_id)`` for progress and the
    saved policy. Requires `uv sync --group rl`.

    Observations are qpos + qvel; actions in [-1, 1] are scaled to each actuator's ctrlrange.
    reward:
    - "auto" (default): the task for a recognised robot, else "upright". The result says which.
    - tasks "cartpole", "hopper", "walker2d", "ant", "humanoid" (Gymnasium's definitions) and
      "go2", "h1" (basic: forward speed + staying up - effort). The episode ends when the
      robot falls. A task is refused on a model it was not written for.
    - generic, for any model: "upright" (centre-of-mass height), "forward" (centre-of-mass
      speed along +x), "still" (negative squared joint speed).

    ## Return Format
    {"success": bool, "job_id": str, "state": "running", "algorithm": str, "reward": str, "total_timesteps": int, "error": str|None}

    ## Examples
    train_policy(model_name="cartpole")
    train_policy(model_name="ant", algorithm="SAC", total_timesteps=200000, reward="forward")
    """
    depot = _load_depot()
    if model_name not in depot:
        return {"success": False, "error": f"Model '{model_name}' not found in depot"}
    algo = algorithm.upper()
    if algo not in _RL_ALGORITHMS:
        return {
            "success": False,
            "error": f"Unknown algorithm '{algorithm}'. Supported: {list(_RL_ALGORITHMS)}",
        }
    if reward not in REWARD_CHOICES:
        return {
            "success": False,
            "error": f"Unknown reward '{reward}'. Supported: {list(REWARD_CHOICES)}",
        }
    try:
        reward = resolve_reward(reward, depot[model_name]["path"])
    except ValueError as e:
        return {"success": False, "error": str(e)}
    missing = _rl_extras_missing()
    if missing:
        return {
            "success": False,
            "error": f"RL extras not installed ({missing} missing). Run: uv sync --group rl",
        }

    job_id = f"rl_{model_name}_{uuid.uuid4().hex[:6]}"
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    status = {
        "state": "running",
        "model_name": model_name,
        "algorithm": algo,
        "reward": reward,
        "total_timesteps": total_timesteps,
        "timesteps_done": 0,
        "started_at": time.time(),
    }
    (job_dir / "rl_status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    cmd = [
        sys.executable,
        str(Path(__file__).parent / "rl_trainer.py"),
        "--model-path",
        depot[model_name]["path"],
        "--job-dir",
        str(job_dir),
        "--timesteps",
        str(total_timesteps),
        "--algorithm",
        algo,
        "--reward",
        reward,
    ]
    log_fh = open(job_dir / "trainer.log", "w", encoding="utf-8")  # noqa: SIM115 - owned by child
    subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
    return {"success": True, "job_id": job_id, **status}


@mcp.tool(annotations=_READ_ONLY)
def training_status(job_id: str) -> dict:
    """Progress and result of a train_policy job.

    ## Return Format
    {"success": bool, "job_id": str, "state": "running"|"completed"|"failed", "timesteps_done": int, "total_timesteps": int, "mean_episode_reward": float|None, "model_saved": str|None, "error": str|None}

    ## Examples
    training_status(job_id="rl_cartpole_a1b2c3")
    """
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id or ""):
        return {"success": False, "error": f"Invalid job id '{job_id}'"}
    try:
        status = _read_state(JOBS_DIR / job_id, "rl_status.json")
    except (StateUnreadable, OSError) as e:
        return {"success": False, "error": f"Status not readable: {e}"}
    if status is None:
        return {"success": False, "error": f"No training job '{job_id}'"}
    return {"success": True, "job_id": job_id, **status}


# ---------------------------------------------------------------------------
# Skills as MCP resources
# ---------------------------------------------------------------------------

_SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@mcp.resource("skill://{name}")
def get_skill(name: str) -> str:
    """Get a skill's markdown content by name.

    Skills teach an LLM how to use the MuJoCo server effectively.
    """
    skill_path = _SKILLS_DIR / name / "SKILL.md"
    if skill_path.exists():
        return skill_path.read_text(encoding="utf-8")
    return f"Skill '{name}' not found"


# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------


@mcp.prompt()
def debug_crashed_sim(job_id: str) -> str:
    """Guide to debug a crashed simulation from logs."""
    return f"""You are debugging simulation job {job_id}.

1. Read the runner log: analyze_sim_logs(job_id="{job_id}")
2. Check if the model is valid: list_models()
3. If the root cause is a model issue, try a different model
4. If it's a rendering issue, restart with headless=True"""


@mcp.prompt()
def tune_control_policy(job_id: str) -> str:
    """Guide to tune actuator controls for a running sim."""
    return f"""You are tuning control parameters for simulation job {job_id}.

1. Read the current state: get_state(job_id="{job_id}")
2. Analyze the robot posture: analyze_sim_state(job_id="{job_id}")
3. Suggest control values for each actuator
4. Apply with: apply_control(job_id="{job_id}", ctrl={{...}})
5. Re-read state and iterate"""


@mcp.prompt()
def compare_two_models(model_a: str, model_b: str) -> str:
    """Guide to compare two loaded models in the depot."""
    return f"""Comparing models '{model_a}' and '{model_b}'.

1. Check both models exist: list_models()
2. Start both sims simultaneously
3. Compare joint counts, body counts, actuator counts
4. Analyze differences in complexity and capabilities"""


# ---------------------------------------------------------------------------
# Prefab UI cards
# ---------------------------------------------------------------------------


@mcp.tool(app=True)
async def show_sim_status_card() -> dict:
    """Show server health, MuJoCo version, and active jobs as a rich card.

    ## Return Format
    {"success": bool, "mujoco_version": str|None, "models_in_depot": int, "active_jobs": int}

    ## Examples
    show_sim_status_card()
    """
    from prefab_ui import PrefabApp
    from prefab_ui.components import Heading, Row

    status = sim_status()
    with PrefabApp(title="MuJoCo Server Status") as app:
        Heading("Server Health")
        Row(
            label="MuJoCo",
            value=status.get("mujoco_version")
            or ("Available" if status.get("mujoco_available") else "N/A"),
        )
        Row(label="Models in Depot", value=str(status.get("models_in_depot", 0)))
        Row(label="Active Jobs", value=str(status.get("active_jobs", 0)))
        Row(
            label="Jobs Directory",
            value="OK" if status.get("jobs_dir_exists") else "Missing",
        )
    return {
        "content": f"MuJoCo: {status.get('mujoco_version')}, Models: {status.get('models_in_depot', 0)}, Jobs: {status.get('active_jobs', 0)}",
        "structured_content": app,
    }


@mcp.tool(app=True)
async def show_models_card() -> dict:
    """Show all loaded models as a rich card with metadata.

    ## Return Format
    {"success": bool, "models": dict, "count": int}

    ## Examples
    show_models_card()
    """
    from prefab_ui import PrefabApp
    from prefab_ui.components import Heading, Row

    depot = _load_depot()
    with PrefabApp(title="Model Depot") as app:
        Heading(f"{len(depot)} Models Loaded")
        for name, info in list(depot.items())[:20]:
            meta = info.get("metadata", {})
            parts = f"{meta.get('joint_count', '?')}j {meta.get('body_count', '?')}b {meta.get('actuator_count', '?')}a"
            Row(label=name, value=parts)
    return {"content": f"Models: {len(depot)}", "structured_content": app}


@mcp.tool(app=True)
async def show_jobs_card() -> dict:
    """Show active and completed simulation jobs as a rich card.

    ## Return Format
    {"success": bool, "active": list, "completed": list, "total": int}

    ## Examples
    show_jobs_card()
    """
    from prefab_ui import PrefabApp
    from prefab_ui.components import Heading, Row

    active = []
    completed = []
    for _jid, job in list(_job_states.items()):
        d = job.info()
        if job.state in (SimState.RUNNING, SimState.STARTING):
            active.append(d)
        else:
            completed.append(d)

    with PrefabApp(title="Simulation Jobs") as app:
        Heading(f"{len(active)} Active, {len(completed)} Completed")
        for j in active[:10]:
            Row(
                label=j.get("job_id", "?"),
                value=f"{j.get('model_name', '?')} - {j.get('state', '?')}",
            )
        if completed:
            Heading("Recent Completed")
            for j in completed[:5]:
                Row(
                    label=j.get("job_id", "?"),
                    value=f"{j.get('model_name', '?')} - completed",
                )
    return {
        "content": f"Jobs: {len(active)} active, {len(completed)} completed",
        "structured_content": app,
    }


# ---------------------------------------------------------------------------
# GPU
# ---------------------------------------------------------------------------


@mcp.tool(annotations=_READ_ONLY)
def gpu_status() -> dict:
    """Show the GPU: memory used and free, and which programs hold it.

    Only RL training and rendering use the GPU; physics runs on the CPU. Call this before
    train_policy to see whether other programs (a loaded Ollama model, other servers) are
    in the way, then free_gpu to clear them.

    ## Return
    {"success": bool, "available": bool, "name": str, "utilization": int,
     "memory_used_mib": int, "memory_total_mib": int, "memory_free_mib": int,
     "holders": [{"pid", "label", "memory_mib", "kind", "can_end", "why_not"}],
     "ollama_models": [{"name", "vram_mib"}], "note": str}
    kind is "ollama", "system", "mujoco" (this server's own) or "app"; only "app" can be ended.

    ## Examples
    gpu_status()
    """
    from mujoco_mcp import gpu

    return {"success": True, **gpu.status()}


@mcp.tool(annotations=_DESTRUCTIVE)
def free_gpu(unload_ollama: bool = True, end_pids: list[int] | None = None) -> dict:
    """Free GPU memory: unload Ollama's models and end the programs named.

    Unloading is harmless: Ollama loads a model again at its next request. Ending a program
    is not - it is closed without saving, so name a pid only when the user asked for it.
    A pid is refused unless gpu_status lists it with can_end true.

    ## Args
    unload_ollama: Unload every model Ollama has in memory. Default True.
    end_pids: pids from gpu_status to end. Default none.

    ## Return
    {"success": bool, "unloaded": [str], "unload_failed": [str], "ended": [int],
     "refused": [{"pid", "reason"}], "freed_mib": int, "before": {...}, "after": {...}}

    ## Examples
    free_gpu()
    free_gpu(unload_ollama=False, end_pids=[16232])
    """
    from mujoco_mcp import gpu

    return gpu.free(unload_ollama=unload_ollama, end_pids=end_pids)


@mcp.tool(annotations=_DESTRUCTIVE)
def shutdown_server(confirm: bool = False) -> dict:
    """Gracefully shut down the mujoco-mcp server process.

    Stops running simulation subprocesses, then exits. Requires
    confirm=True to prevent accidental termination.

    ## Return Format
    {"success": bool, "message": str}

    ## Examples
    shutdown_server(confirm=True)
    """
    if not confirm:
        return {
            "success": False,
            "message": "Confirmation required - call shutdown_server(confirm=True) to shut down.",
        }
    for _jid, job in list(_job_states.items()):
        if job.state in (SimState.RUNNING, SimState.STARTING):
            try:
                proc = job.process
                if proc is not None and proc.poll() is None:
                    proc.terminate()
            except Exception:  # noqa: BLE001 - best-effort cleanup on shutdown
                logger.exception(
                    "Failed to terminate sim process for job %s during shutdown",
                    _jid,
                )
    import threading

    threading.Timer(0.5, os._exit, args=[0]).start()
    return {"success": True, "message": "Server shutting down."}


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    mcp.run()
