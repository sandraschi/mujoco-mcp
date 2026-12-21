import argparse
import contextlib
import json
import logging
import os
import time
from pathlib import Path

import mujoco
import numpy as np

try:  # imported as a package module (tests, tools)
    from . import viewer_assets
except ImportError:  # run as a script: this file's folder is on sys.path
    import viewer_assets  # pyright: ignore[reportMissingImports]

logger = logging.getLogger("mujoco_mcp.sim_runner")


def _png_encode(rgb: np.ndarray, width: int, height: int) -> bytes:
    import struct
    import zlib

    raw = b""
    for y in range(height):
        # One filter byte per scanline, then that scanline's RGB bytes.
        # rgb is (H, W, 3); rgb[y] is one row.
        raw += b"\x00" + rgb[y].tobytes()
    compressed = zlib.compress(raw)

    chunks = []

    def chunk(ctype: bytes, data: bytes):
        c = ctype + data
        chunks.append(struct.pack(">I", len(data)))
        chunks.append(c)
        chunks.append(struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF))

    chunks.insert(0, b"\x89PNG\r\n\x1a\n")
    chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    chunk(b"IDAT", compressed)
    chunk(b"IEND", b"")
    return b"".join(chunks)


TRAJECTORY_SCHEMA_VERSION = 1
MAX_FRAMES = 200
# Geom groups the MuJoCo viewer shows by default; Menagerie keeps collision geoms in group 3.
VISIBLE_GROUPS = (0, 1, 2)


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file and rename, so a reader never sees a half-written file.

    On Windows the rename fails while a reader holds the target open; that write is skipped
    (the previous complete state stays) rather than crashing the simulation.
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.replace(tmp, path)
    except PermissionError:
        tmp.unlink(missing_ok=True)


def pace_delay(sim_elapsed: float, wall_elapsed: float, speed: float) -> float:
    """Seconds to sleep so sim time advances at ``speed`` x wall time; 0 = unthrottled."""
    if speed <= 0:
        return 0.0
    return max(0.0, sim_elapsed / speed - wall_elapsed)


def prune_frames(frame_dir: Path, keep: int = MAX_FRAMES) -> None:
    """Delete all but the newest ``keep`` frames (names sort by step)."""
    frames = sorted(frame_dir.glob("frame_*.png"))
    for old in frames[: max(0, len(frames) - keep)]:
        old.unlink(missing_ok=True)


def apply_sweep(model, sweep: dict) -> None:
    """Apply one population variant's physics parameters to a compiled model.

    ``gravity`` (z, or [x, y, z]), ``timestep``, ``damping`` (all dofs), ``friction``
    (sliding friction of all geoms), ``wind`` ([x, y, z]), ``density``, ``viscosity``.
    An unknown parameter raises, so a variant never silently runs the default physics.
    """
    for param, value in sweep.items():
        if param == "gravity":
            if isinstance(value, (list, tuple)):
                model.opt.gravity[:] = value
            else:
                model.opt.gravity[2] = float(value)
        elif param == "timestep":
            model.opt.timestep = float(value)
        elif param == "damping":
            model.dof_damping[:] = float(value)
        elif param == "friction":
            model.geom_friction[:, 0] = float(value)
        elif param == "wind":
            model.opt.wind[:] = value
        elif param in ("density", "viscosity"):
            setattr(model.opt, param, float(value))
        else:
            raise ValueError(
                f"Unknown sweep parameter {param!r}. Supported: gravity, timestep, damping, "
                "friction, wind, density, viscosity"
            )


def geom_specs(model) -> list[dict]:
    """Visible geoms as primitives in their body frame, for the web 3D viewer.

    Positions and quaternions are MuJoCo's own (Z up, quaternion w x y z). ``mesh``, ``hfield``
    and ``tex`` are ids into the job's assets.bin (see viewer_assets), -1 when not used.
    """
    specs = []
    for i in range(model.ngeom):
        if int(model.geom_group[i]) not in VISIBLE_GROUPS:
            continue
        rgba = model.geom_rgba[i].tolist()
        mat = int(model.geom_matid[i])
        if mat >= 0:
            rgba = model.mat_rgba[mat].tolist()
        gtype = mujoco.mjtGeom(int(model.geom_type[i])).name.removeprefix("mjGEOM_").lower()
        specs.append(
            {
                "name": mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_GEOM, i) or f"geom_{i}",
                "type": gtype,
                "body": int(model.geom_bodyid[i]),
                "size": model.geom_size[i].tolist(),
                "pos": model.geom_pos[i].tolist(),
                "quat": model.geom_quat[i].tolist(),
                "rgba": rgba,
                "mesh": int(model.geom_dataid[i]) if gtype == "mesh" else -1,
                "hfield": int(model.geom_dataid[i]) if gtype == "hfield" else -1,
                "tex": viewer_assets.texture_of(model, i),
                "texrepeat": model.mat_texrepeat[mat].tolist() if mat >= 0 else [1.0, 1.0],
                "texuniform": bool(model.mat_texuniform[mat]) if mat >= 0 else False,
            }
        )
    return specs


def display_ready() -> bool:
    """Whether this process can open a window.

    MuJoCo's viewer does not raise when GLFW cannot start (no display, no GL): it ends the
    process, and the simulation with it. So this is asked first.
    """
    try:
        import warnings

        import glfw

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return bool(glfw.init())
    except Exception:  # noqa: BLE001 - any failure here means "no window", never a crash
        return False


def _launch_passive(model, data):
    import mujoco.viewer

    return mujoco.viewer.launch_passive(model, data)


class NativeViewer:
    """MuJoCo's own desktop viewer on this job's model and data, opened on request.

    The server asks with ``viewer_open.signal`` / ``viewer_close.signal`` (their text is a
    request id) and reads the answer from ``viewer.json``: ``state`` is ``open``, ``closed``
    or ``unavailable``, with a ``reason`` and the ``request`` it answers.
    """

    POLL_SECONDS = 0.1
    SYNC_SECONDS = 1 / 60

    def __init__(self, job_dir: Path, model, data, launch=None, display_ready=display_ready):
        self.job_dir = job_dir
        self.model = model
        self.data = data
        self._launch = launch or _launch_passive
        self._display_ready = display_ready
        self._window = None
        self._last_poll = float("-inf")
        self._last_sync = float("-inf")

    def _report(self, state: str, reason: str | None = None, request: str | None = None) -> None:
        status = {"state": state, "reason": reason, "request": request, "pid": os.getpid()}
        atomic_write_text(self.job_dir / "viewer.json", json.dumps(status))

    def _take(self, action: str) -> str | None:
        """The request id of a pending signal, consuming it; None when there is none."""
        signal = self.job_dir / f"viewer_{action}.signal"
        try:
            request = signal.read_text(encoding="utf-8").strip()
            if not request:
                # Still being written. Answering it would answer nobody: leave it for the next look.
                return None
            signal.unlink(missing_ok=True)
        except OSError:
            return None
        return request

    def _open(self, request: str) -> None:
        if self._window is not None:
            self._report("open", "already open", request)
            return
        if not self._display_ready():
            self._report("unavailable", "no display or OpenGL on this machine", request)
            return
        try:
            self._window = self._launch(self.model, self.data)
        except Exception as e:  # noqa: BLE001 - a window that will not open must not end the sim
            self._window = None
            self._report("unavailable", f"viewer failed to open: {e}", request)
            return
        self._report("open", None, request)

    def _close(self, reason: str, request: str | None = None) -> None:
        window, self._window = self._window, None
        if window is not None:
            try:
                window.close()
            except Exception as e:  # noqa: BLE001
                logger.warning("Viewer close failed: %s", e)
        self._report("closed", reason, request)

    def poll(self) -> None:
        """Answer pending requests and notice a window the user closed."""
        request = self._take("open")
        if request is not None:
            self._open(request)
        request = self._take("close")
        if request is not None:
            self._close("closed on request", request)
        elif self._window is not None and not self._window.is_running():
            self._close("window closed by the user")

    def lock(self):
        """Held around mj_step: the window draws from the same data on its own thread."""
        if self._window is None:
            return contextlib.nullcontext()
        return self._window.lock()

    def sync(self, now: float | None = None) -> None:
        """Hand the current state to the window, at most 60 times a second."""
        if self._window is None:
            return
        now = time.monotonic() if now is None else now
        if now - self._last_sync < self.SYNC_SECONDS:
            return
        self._last_sync = now
        try:
            self._window.sync()
        except Exception as e:  # noqa: BLE001
            logger.warning("Viewer sync failed: %s", e)

    def tick(self) -> None:
        """Called every step; does the file polling at 10 Hz and the redraw at 60 Hz."""
        now = time.monotonic()
        if now - self._last_poll >= self.POLL_SECONDS:
            self._last_poll = now
            self.poll()
        self.sync(now)

    def shutdown(self) -> None:
        if self._window is not None:
            self._close("simulation ended")


def _state_dict(model, data, step: int, actuator_map: dict, sensor_map: dict) -> dict:
    """Serialize the current simulation state as a JSON-ready dict."""
    sensor_readings = {}
    # sensor_adr / sensor_dim live on MjModel, not MjData (AttributeError crashed every
    # model with sensors on its first state write).
    for name, i in sensor_map.items():
        try:
            adr = int(model.sensor_adr[i])
            dim = int(model.sensor_dim[i])
            sensor_readings[name] = data.sensordata[adr : adr + dim].tolist()
        except (IndexError, ValueError):
            sensor_readings[name] = []

    body_pos = []
    body_quat = []
    for i in range(model.nbody):
        body_pos.append(data.xpos[i].tolist())
        body_quat.append(data.xquat[i].tolist())

    return {
        "time": float(data.time),
        "step": step,
        "qpos": data.qpos.tolist() if model.nq > 0 else [],
        "qvel": data.qvel.tolist() if model.nv > 0 else [],
        "actuator_values": {name: float(data.ctrl[idx]) for name, idx in actuator_map.items()},
        "sensor_readings": sensor_readings,
        "body_positions": body_pos,
        "body_orientations": body_quat,
    }


def _write_state(path: Path, model, data, step: int, actuator_map: dict, sensor_map: dict):
    atomic_write_text(path, json.dumps(_state_dict(model, data, step, actuator_map, sensor_map)))


def _trajectory_meta(
    model,
    data,
    step: int,
    metadata: dict,
    actuator_map: dict,
    sensor_map: dict,
) -> dict:
    """Bind a recording session to the measured state it started from.

    ``expected_start`` is the frame the recording begins at, so a consumer can
    tell whether a playback is anchored to the state it claims to be.
    """
    return {
        "schema_version": TRAJECTORY_SCHEMA_VERSION,
        "recorded_at_step": step,
        "expected_start": _state_dict(model, data, step, actuator_map, sensor_map),
        "model_path": metadata.get("model_path"),
        "nq": metadata.get("nq"),
        "nv": metadata.get("nv"),
        "nu": metadata.get("nu"),
        "joint_names": metadata.get("joint_names", []),
        "actuator_names": metadata.get("actuator_names", []),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--jobs-dir", required=True)
    parser.add_argument("--headless", action="store_true", default=True)
    parser.add_argument("--render", action="store_true", default=False)
    parser.add_argument("--frame-interval", type=int, default=50)
    parser.add_argument("--max-frames", type=int, default=MAX_FRAMES)
    parser.add_argument(
        "--speed", type=float, default=1.0, help="sim seconds per wall second; 0 = unthrottled"
    )
    parser.add_argument(
        "--duration", type=float, default=0.0, help="stop after this much sim time; 0 = run on"
    )
    args = parser.parse_args()

    job_dir = Path(args.jobs_dir) / args.job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    state_path = job_dir / "state.json"
    control_path = job_dir / "control.json"
    stop_path = job_dir / "stop.signal"
    record_path = job_dir / "record.signal"
    trajectory_path = job_dir / "trajectory.jsonl"
    meta_path = job_dir / "trajectory.meta.json"
    frame_dir = job_dir / "frames" if args.render else None

    if frame_dir:
        frame_dir.mkdir(exist_ok=True)

    try:
        model = mujoco.MjModel.from_xml_path(args.model_path)
        sweep_path = job_dir / "sweep.json"
        sweep = json.loads(sweep_path.read_text(encoding="utf-8")) if sweep_path.exists() else {}
        apply_sweep(model, sweep)
    except Exception as e:
        (job_dir / "error.txt").write_text(str(e), encoding="utf-8")
        raise
    data = mujoco.MjData(model)

    actuator_map = {}
    for i in range(model.nu):
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_ACTUATOR, i) or f"actuator_{i}"
        actuator_map[name] = i

    sensor_map = {}
    for i in range(model.nsensor):
        name = mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_SENSOR, i) or f"sensor_{i}"
        sensor_map[name] = i

    renderer = None
    if args.render:
        try:
            renderer = mujoco.Renderer(model)
        except Exception as e:  # noqa: BLE001 - no GL context raises mujoco.FatalError
            logger.warning("Renderer init failed (continuing without): %s", e)
            renderer = None

    body_parents = []
    for i in range(model.nbody):
        parent = model.body_parentid[i]
        body_parents.append(int(parent) if parent >= 0 else -1)

    geoms = geom_specs(model)
    assets = viewer_assets.encode(model, geoms)
    if assets:
        (job_dir / "assets.bin").write_bytes(assets)

    metadata = {
        "model_path": args.model_path,
        "headless": args.headless,
        "speed": args.speed,
        "sweep": sweep,
        "geoms": geoms,
        "has_assets": bool(assets),
        "nq": model.nq,
        "nv": model.nv,
        "nu": model.nu,
        "actuator_names": list(actuator_map.keys()),
        "sensor_names": list(sensor_map.keys()),
        "body_names": [
            mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, i) or f"body_{i}"
            for i in range(model.nbody)
        ],
        "body_parents": body_parents,
        "joint_names": [
            mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_JOINT, i) or f"joint_{i}"
            for i in range(model.njnt)
        ],
    }
    (job_dir / "metadata.json").write_text(json.dumps(metadata, indent=2))

    dt = model.opt.timestep
    step = 0
    _write_state(state_path, model, data, step, actuator_map, sensor_map)

    recording = False
    native_viewer = NativeViewer(job_dir, model, data)
    max_steps = round(args.duration / dt) if args.duration > 0 else 0
    wall_start = time.monotonic()

    try:
        while not stop_path.exists() and not (max_steps and step >= max_steps):
            if control_path.exists():
                try:
                    ctrl_cmds = json.loads(control_path.read_text())
                    for key, val in ctrl_cmds.items():
                        if key in actuator_map:
                            data.ctrl[actuator_map[key]] = float(val)
                        else:
                            try:
                                idx = int(key)
                                if 0 <= idx < model.nu:
                                    data.ctrl[idx] = float(val)
                            except ValueError:
                                pass
                    control_path.unlink(missing_ok=True)
                except (json.JSONDecodeError, OSError, ValueError):
                    logger.warning("Control parse failed")

            with native_viewer.lock():
                mujoco.mj_step(model, data)
            step += 1
            native_viewer.tick()

            if step % 5 == 0:
                _write_state(state_path, model, data, step, actuator_map, sensor_map)
                if recording:
                    # Append - write_text() here truncated the file to the
                    # newest frame, so a "recording" was always one frame long.
                    with trajectory_path.open("a", encoding="utf-8") as handle:
                        handle.write(state_path.read_text(encoding="utf-8") + "\n")

            if record_path.exists():
                record_path.unlink(missing_ok=True)
                if not recording:
                    recording = True
                    meta_path.write_text(
                        json.dumps(
                            _trajectory_meta(model, data, step, metadata, actuator_map, sensor_map),
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
                    # The first frame IS expected_start, so the binding is exact
                    # rather than "whatever the runner saw a few steps later".
                    trajectory_path.write_text(
                        json.dumps(_state_dict(model, data, step, actuator_map, sensor_map)) + "\n",
                        encoding="utf-8",
                    )
                    logger.info("Recording started at step %d", step)
                else:
                    logger.info("Ignoring record.signal at step %d - already recording", step)

            if renderer and step % args.frame_interval == 0:
                try:
                    renderer.update_scene(data)
                    rgb = renderer.render()
                    height, width = rgb.shape[:2]
                    png = _png_encode(rgb, width, height)
                    (frame_dir / f"frame_{step:08d}.png").write_bytes(png)
                    prune_frames(frame_dir, args.max_frames)
                except Exception as e:  # noqa: BLE001 - a failed frame must not end the sim
                    logger.warning("Render failed at step %d: %s", step, e)

            # Pace against the wall clock (not a fixed sleep per step), and still poll the
            # control and stop files at least every few milliseconds.
            delay = pace_delay(step * dt, time.monotonic() - wall_start, args.speed)
            if delay > 0:
                time.sleep(delay)
    except Exception as e:
        (job_dir / "error.txt").write_text(str(e))
        raise
    finally:
        native_viewer.shutdown()
        (job_dir / "completed.txt").write_text(f"completed at step {step}")
        _write_state(state_path, model, data, step, actuator_map, sensor_map)


if __name__ == "__main__":
    main()
