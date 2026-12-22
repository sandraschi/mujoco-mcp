# mujoco-mcp Tool Reference

26 tools: 12 simulation lifecycle + 5 AI workflow + 2 trajectory + 2 population + 2 RL + 2 GPU + 1 server.

---

## Sim Tools (1-9)

### sim_status

**Description:** Health check — verifies MuJoCo is importable, model depot and jobs directories exist, reports active/completed jobs.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| — | — | — | No parameters |

**Output:**
```json
{
  "mujoco_available": true,
  "mujoco_version": "3.1.6",
  "model_dir_exists": true,
  "models_in_depot": 3,
  "active_jobs": 1,
  "job_states": {"idle": 0, "running": 1, "stopped": 3, "crashed": 0},
  "jobs_dir_exists": true
}
```

**Examples:**
```python
await sim_status()
```

**State machine effect:** None — read-only.

---

### load_model

**Description:** Download an MJCF/XML model from a URL or copy from a local path into the model depot. Parses the XML to extract joint, body, and actuator counts.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| uri | str | Yes | Local file path or http(s) URL of the top-level MJCF file. Everything it references (`<include>`, meshes, textures, height fields) is fetched with it |
| name | str | Yes | Depot name: letters, digits, `_`, `-`, `.` (max 80). The model is stored in `models/<name>/` |

The model is compiled before it is registered; one that does not compile returns `success: false` and leaves any earlier model of that name in place.

**Output:**
```json
{"success": true, "name": "h1", "path": "D:/.../models/h1.xml", "joint_count": 19, "body_count": 17, "actuator_count": 14}
```

**Examples:**
```python
await load_model(uri="https://raw.githubusercontent.com/unitreerobotics/unitree_mujoco/main/data/h1.xml", name="h1")
await load_model(uri="C:/models/my_robot.xml", name="my_robot")
```

**State machine effect:** IDLE → MODEL_LOADED

---

### start_sim

**Description:** Launch a MuJoCo simulation as a background subprocess. Polls for a metadata.json to confirm the runner initialised. Returns a job_id for lifecycle management.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| model_name | str | Yes | Name from load_model or list_models |
| headless | bool | No | Run without GUI viewer (default: True) |
| render | bool | No | Enable offscreen frame rendering (requires headless=True; default: False). The newest 200 frames are kept |
| speed | float | No | Sim seconds per real second (default 1.0 = real time; 0 = as fast as possible) |

**Output:**
```json
{"success": true, "message": "Simulation running.", "job_id": "a1b2c3d4", "model_name": "h1", "headless": true, "render": false, "state": "running"}
```

**Examples:**
```python
await start_sim(model_name="h1", headless=True)
await start_sim(model_name="go2", headless=False)
await start_sim(model_name="h1", headless=True, render=True)
```

**State machine effect:** MODEL_LOADED → STARTING → RUNNING (or CRASHED)

---

### stop_sim

**Description:** Stop a running simulation by writing a stop.signal and terminating the process. Waits 5 seconds for graceful exit, then kills.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Job ID returned by start_sim |

**Output:**
```json
{"success": true, "message": "Job a1b2c3d4: stopped.", "job_id": "a1b2c3d4", "state": "stopped", "error": null}
```

**Examples:**
```python
await stop_sim(job_id="a1b2c3d4")
```

**State machine effect:** RUNNING → STOPPING → STOPPED (or CRASHED on timeout)

---

### get_state

**Description:** Read the latest simulation state from the job directory — joint positions (qpos), velocities (qvel), sensor readings, and simulation time.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Job ID returned by start_sim |

**Output:**
```json
{"success": true, "job_id": "a1b2c3d4", "qpos": [0.0, ...], "qvel": [0.0, ...], "time": 1.234, "sensors": {...}}
```

**Examples:**
```python
await get_state(job_id="a1b2c3d4")
```

**State machine effect:** None — read-only.

---

### apply_control

**Description:** Write actuator control values to the job's control.json for the sim runner to pick up on its next step.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Target simulation job ID |
| ctrl | dict | Yes | Dict mapping actuator names or indices to float values |

**Output:**
```json
{"success": true, "job_id": "a1b2c3d4", "applied": ["hip_joint", "knee_joint"]}
```

**Examples:**
```python
await apply_control(job_id="a1b2c3d4", ctrl={"hip_joint": 0.5, "knee_joint": -0.3})
await apply_control(job_id="a1b2c3d4", ctrl={"0": 0.0, "1": 0.5})
```

**State machine effect:** None — control write is transparent to state.

---

### list_models

**Description:** List all models stored in the depot with their source URI and parsed metadata.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| — | — | — | No parameters |

**Output:**
```json
{"success": true, "models": {"h1": {"uri": "https://...", "path": "D:/...", "metadata": {...}}}, "count": 3}
```

**Examples:**
```python
await list_models()
```

**State machine effect:** None — read-only.

---

### list_props

**Description:** List the props `compose_scene` can place, with their parameters and defaults, and the fields an item of a scene may carry.

| Prop | Default | Parameters |
|------|---------|------------|
| `box` | loose | `size` [x, y, z] |
| `ball` | loose | `radius` |
| `cylinder` | loose, upright | `radius`, `height` |
| `capsule` | loose, lying along x | `radius`, `length` |
| `ramp` | fixed, climbs towards +x | `length`, `width`, `angle` (degrees), `thickness` |
| `stairs` | fixed, climbs towards +x | `steps`, `rise`, `run`, `width` |
| `table` | loose | `length`, `width`, `height` |
| `wall` | fixed, runs along x | `length`, `height`, `thickness` |
| `hurdle` | fixed, bar across x | `width`, `height` |

**Output:**
```json
{"success": true, "props": {"box": {"description": "A box. Loose by default.", "fixed": false, "mass": 1.0, "rgba": [0.85, 0.45, 0.2, 1], "params": {"size": {"default": [0.2, 0.2, 0.2], "description": "Full extents [x, y, z] in metres"}}}}, "prop_item": {}, "model_item": {}}
```

**State machine effect:** None — read-only.

---

### compose_scene

**Description:** Build a new depot model from a base scene plus props and depot robots. A running simulation cannot take new objects, so this is how a robot gets stairs to climb, a box to push or a second robot next to it. The result is a normal depot model: `start_sim` runs it.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| name | str | Yes | Depot name for the scene. An existing model of that name is replaced |
| items | list | Yes | Props and robots, see below |
| base | str | No | `"empty"` (floor, light, sky; the default) or a depot model, which keeps its own floor |

An item is one of:

- `{"prop": "stairs", "pos": [1.5, 0, 0], "yaw": 90, "steps": 6}`: a prop. Fields common to all props: `name`, `pos`, `yaw` (degrees), `fixed`, `mass`, `rgba`, plus the prop's own parameters.
- `{"model": "unitree_go2", "name": "dog", "pos": [0, 0, 0], "yaw": 0}`: a depot model. Its bodies, joints, actuators and keyframes are prefixed with its name (`dog_FL_hip`, `dog_home`). Its own floor, lights and sky are left out. The same model can be used more than once.

`pos` is where the centre of a prop's underside goes, so z = 0 stands it on the floor. For a robot it is an offset from where its own file places it.

**Physics options.** MuJoCo keeps one set of options (timestep, friction cone, `impratio`, solver) per model. With the `empty` base the scene takes those of its first robot; with a depot model as base it keeps the base's. `physics_from` says which, and `notes` lists every robot whose own options differ and were not carried over. A Unitree Go2 alone in a composed scene steps identically to its own file (checked over 1000 steps from the home keyframe).

**Output:**
```json
{"success": true, "name": "yard", "path": ".../models/yard/scene.xml", "items": [{"name": "dog", "model": "unitree_go2", "pos": [0, 0, 0], "yaw": 0, "prefix": "dog_"}, {"name": "stairs1", "prop": "stairs", "pos": [1.5, 0, 0], "yaw": 0, "fixed": true}], "physics_from": "dog", "notes": [], "files": 19, "joint_count": 13, "body_count": 14, "actuator_count": 12}
```

**Examples:**
```python
await compose_scene(name="yard", items=[{"model": "unitree_go2", "name": "dog"}, {"prop": "stairs", "pos": [1.5, 0, 0]}])
await compose_scene(name="pile", items=[{"prop": "box", "pos": [0, 0, 0.2 * i]} for i in range(5)])
await compose_scene(name="pair", base="unitree_go2", items=[{"model": "unitree_h1", "pos": [0, 1.5, 0]}])
```

**Limits:** props are primitives (no meshes); the ramp is a tilted board, not a solid wedge; a robot's actuators are not driven by anything, so without control it stands or falls as in its own file; models that use six-file cube textures are refused.

**State machine effect:** None. Registers a model.

---

### list_jobs

**Description:** List active and completed simulation jobs with state machine info.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| — | — | — | No parameters |

**Output:**
```json
{"success": true, "active": [{"job_id": "a1b2c3d4", ...}], "completed": [...], "total": 4}
```

**Examples:**
```python
await list_jobs()
```

**State machine effect:** None — read-only.

---

### export_frame

**Description:** Export the most recent offscreen render frame as a base64-encoded PNG. Requires the job to have been started with `render=True`.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Sim job ID |

**Output:**
```json
{"success": true, "job_id": "a1b2c3d4", "frame_base64": "iVBORw0KGgo...", "frame_count": 47, "latest_frame": "frame_0047.png"}
```

**Examples:**
```python
await export_frame(job_id="a1b2c3d4")
```

---

### native_viewer

**Description:** Open, close or check MuJoCo's own desktop viewer window on a running sim. The window opens on the machine the server runs on, inside the simulation's process. It shows MuJoCo's own rendering with contacts, joints, tendons and the built-in panels, which the web 3D viewer does not. Dragging a body in the window perturbs the running sim. Its Pause and Run buttons are inactive, and closing the window by hand does not stop the sim.

`open` and `close` wait up to 10 s for the simulation to answer. On a machine with no display or no OpenGL, `open` fails with state `unavailable` and the sim keeps running. `status` reads the last answer and asks for nothing.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Sim job ID |
| action | `"open"` \| `"close"` \| `"status"` | No | Default `"open"` |

**Output:**
```json
{"success": true, "job_id": "a1b2c3d4", "state": "open", "message": "MuJoCo viewer window is open on the server's machine."}
```
```json
{"success": false, "error": "no display or OpenGL on this machine", "error_type": "viewer_unavailable", "job_id": "a1b2c3d4", "state": "unavailable"}
```

**Examples:**
```python
await native_viewer(job_id="a1b2c3d4")
await native_viewer(job_id="a1b2c3d4", action="close")
```

**State machine effect:** None on the job. One window per job.

**State machine effect:** None — read-only.

---

## AI Workflow Tools (10-14)

### agentic_sim_workflow

**Description:** Asks a language model to plan a multi-step simulation workflow and returns the plan as text (it does not call the tools itself). The local Ollama model answers; if Ollama is not running and the client offers sampling, the client's model is asked instead (on the 2026-07-28 protocol the tool first returns an input request and the client calls it again with the answer). The same applies to the other AI tools; `sampling_used` / `source` say which model answered.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| goal | str | Yes | Natural language description of what to achieve |
| ctx | Context | Yes | FastMCP context (injected automatically) |

**Output:**
```json
{"success": true, "message": "Workflow completed.", "plan_and_result": "1. Load model... 2. Start sim...", "sampling_used": true}
```

**Examples:**
```python
await agentic_sim_workflow(goal="Load the Unitree H1 model and start a sim")
await agentic_sim_workflow(goal="Start a sim, apply some torques, then check the state")
```

**State machine effect:** Depends on the tools the LLM calls.

---

### natural_language_control

**Description:** Converts a natural language command to actuator values. Reads actuator names from metadata, asks the LLM to produce values, and writes the result to control.json.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| prompt | str | Yes | Natural language command (e.g. "bend the right knee 30 degrees") |
| job_id | str | Yes | Active sim job ID |
| ctx | Context | Yes | FastMCP context (injected automatically) |

**Output:**
```json
{"success": true, "message": "Generated 3 actuator commands.", "controls": {"hip_joint": 0.5}, "source": "sampling"}
```

**Examples:**
```python
await natural_language_control(prompt="stand up straight", job_id="a1b2c3d4")
await natural_language_control(prompt="bend the right knee 30 degrees", job_id="a1b2c3d4")
```

**State machine effect:** None — writes control.json, no state transition.

---

### analyze_sim_state

**Description:** Reads the current sim state (joint positions, velocities, sensors) and asks the LLM to produce a natural-language analysis of robot behaviour.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Sim job ID to analyze |
| ctx | Context | Yes | FastMCP context (injected automatically) |

**Output:**
```json
{"success": true, "message": "State analyzed.", "analysis": "The robot is standing upright...", "sampling_used": true}
```

**Examples:**
```python
await analyze_sim_state(job_id="a1b2c3d4")
```

**State machine effect:** None — read-only.

---

### analyze_sim_logs

**Description:** Reads the sim runner log and asks the LLM to diagnose any issues. Useful after a crash or unexpected behaviour.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Sim job ID |
| ctx | Context | Yes | FastMCP context (injected automatically) |

**Output:**
```json
{"success": true, "message": "Logs analyzed.", "analysis": "The simulation crashed because...", "sampling_used": true}
```

**Examples:**
```python
await analyze_sim_logs(job_id="a1b2c3d4")
```

**State machine effect:** None — read-only.

---

### discover_model

**Description:** Given a natural-language description, asks the LLM to suggest GitHub raw URLs for matching MuJoCo MJCF/XML models. Downloads and validates each URL; valid models are loaded into the depot.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| description | str | Yes | Description of the model to find |
| ctx | Context | Yes | FastMCP context (injected automatically) |

**Output:**
```json
{"success": true, "message": "Loaded 2/3 models.", "models_loaded": [{"url": "...", "name": "h1", ...}], "urls_tried": [...]}
```

**Examples:**
```python
await discover_model(description="Unitree H1 humanoid MuJoCo model")
await discover_model(description="Boston Dynamics Spot MJCF")
```

**State machine effect:** None — only modifies the depot.

---

## Trajectory Tools

A recording is bound to the state it started from. When the runner sees
`record.signal` it writes `trajectory.meta.json` (schema version, model
identity, and `expected_start`) and appends that exact state as frame 0, then
appends one frame every 5 sim steps. `list_trajectories` reports whether a
recording still satisfies that binding.

### record_trajectory

**Description:** Arms recording for a running sim by creating `record.signal`.
The runner starts the recording on its next tick. Calling it again while a
signal is already pending returns `armed: false` rather than double-arming.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Running simulation job id |

**Output:**
```json
{"success": true, "job_id": "abc12345", "armed": true, "message": "Recording armed. ..."}
```

**Examples:**
```python
record_trajectory(job_id="abc12345")
```

**State machine effect:** None — writes a signal file in the job dir.

---

### list_trajectories

**Description:** Inspects the recording and its integrity. Reports frame count,
time range, file size, schema version and an `expected_start` summary, plus an
`integrity` block. A recording that fails any check is reported with the failing
check names — it is never silently treated as usable.

Integrity checks: `frames_present`, `meta_present`, `schema_supported`,
`model_consistent` (qpos/qvel lengths match `nq`/`nv` from meta),
`values_finite`, `time_monotonic`, `start_state_matches` (frame 0 within
`1e-6` of `expected_start.qpos`).

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Simulation job id |

**Output:**
```json
{
  "success": true,
  "job_id": "abc12345",
  "has_trajectory": true,
  "frame_count": 537,
  "time_range": [0.094, 5.45],
  "file_size_bytes": 159879,
  "schema_version": 1,
  "expected_start": {"step": 47, "time": 0.094, "qpos_dims": 1},
  "integrity": {
    "ok": true,
    "checks": {"frames_present": true, "meta_present": true, "schema_supported": true,
               "model_consistent": true, "values_finite": true, "time_monotonic": true,
               "start_state_matches": true},
    "failures": []
  }
}
```

Before anything is recorded, the tool still returns `success: true` with
`has_trajectory: false` and `integrity.ok: false` — "nothing recorded" is a
valid state, not an error.

**Examples:**
```python
list_trajectories(job_id="abc12345")
```

**State machine effect:** None.

---

## Population Tools

### run_population

One background sim per parameter variant. Every value of a parameter is a variant; several
parameters are crossed. Each job runs `duration` seconds of sim time as fast as it can and then
completes.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| model_name | str | Yes | Depot model |
| param_sweeps | list | Yes | `[{"param": str, "values": list}]`. Params: `gravity` (z or [x,y,z]), `timestep`, `damping` (all dofs), `friction` (sliding, all geoms), `wind` ([x,y,z]), `density`, `viscosity`. An unknown param is refused |
| count | int | No | Cap on variants launched (default 5, never above the CPU count) |
| duration | float | No | Sim seconds per job (default 10) |

### population_results

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_ids | list | Yes | Job ids from run_population |

Returns each job's `status` (`running`, `completed`, `crashed`), its `params` and `final_state`.

## RL Tools

Need `uv sync --group rl`. Observations are qpos + qvel; actions in [-1, 1] are scaled to each
actuator's ctrlrange. `auto` uses a per-robot task where one exists; the rest are generic baselines.

### train_policy

Starts training in its own process and returns at once.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| model_name | str | Yes | Depot model (needs at least one actuator) |
| algorithm | str | No | `PPO` (default) or `SAC` |
| total_timesteps | int | No | Default 50000 |
| reward | str | No | `auto` (default): the task for the model if it is one of the seeded robots, else `upright`. Tasks: `cartpole`, `hopper`, `walker2d`, `ant`, `humanoid` (Gymnasium v5 reward and termination), `go2`, `h1` (basic forward walking). A task is refused for a model it was not written for. Generic: `upright` (centre-of-mass height), `forward` (centre-of-mass speed along +x), `still` (negative squared joint speed) |

### training_status

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| job_id | str | Yes | Job id from train_policy |

Returns `state` (`running`, `completed`, `failed`), `timesteps_done`, `mean_episode_reward`,
`model_saved` (policy zip) or `error`.

## Response Invariant

All tools answer with `{"success": bool, ...}` and follow one rule
(`src/mujoco_mcp/responses.py`):

- a successful response may **not** carry `error` / `error_type`
- a failed response **must** carry a non-empty `error`

`ok_response()` and `error_response()` make both violations unrepresentable;
`check_response()` validates a payload built elsewhere. Trajectory tools use
them today; the remaining tools still return dict literals and are a follow-up.

---

## Server Tool (21)

### shutdown_server

**Description:** Gracefully shuts down the mujoco-mcp server process. Stops running
simulation subprocesses, then exits. Requires confirm=True to prevent accidental
termination.

**Inputs:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| confirm | bool | No | Must be True to shut down |

**Output:**
```json
{"success": true, "message": "Server shutting down."}
```

**Examples:**
```python
shutdown_server(confirm=True)
```

**State machine effect:** Terminates running jobs, then exits the server.

---

## GPU Tools

Only RL training and rendering use the GPU; physics runs on the CPU. These two tools show what
else is on the card and clear it before a training run. The RL page of the dashboard has a panel
for both.

### gpu_status

**Description:** The card (memory used/free, load, temperature), the programs holding its memory
(largest first, those under 100 MiB left out) and the models Ollama has loaded. Read-only.

Each holder has a `kind`: `ollama` (cleared by unloading), `system` (desktop compositor and the
like), `mujoco` (this server's own processes) or `app`. Only `app` has `can_end: true`.

On Windows the per-process memory comes from the `GPU Process Memory` performance counters
(nvidia-smi cannot report it there); the call takes two to three seconds.

### free_gpu

**Description:** Unloads Ollama's models and ends the programs named. Marked destructive.

| Name | Type | Required | Description |
|------|------|----------|-------------|
| unload_ollama | bool | No | Unload every model Ollama holds in memory (default true). Ollama loads a model again at its next request |
| end_pids | list[int] | No | pids from `gpu_status` to end. A pid is refused unless it is listed there with `can_end: true`. The program is closed without saving |

**Returns:** `unloaded`, `unload_failed`, `ended`, `refused` (pid and reason), `freed_mib`, and the
status `before` and `after`.
