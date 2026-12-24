# Changelog

## Unreleased

## 0.4.0 (2026-12-24)

### Release preparation (2026-12-24)
- The `.mcpb` starts through `uv`, which installs what the server needs. Before, it ran plain
  `python` and failed wherever the packages were not already installed.
- `GET /api/v1/request-log`: the last 200 requests the backend received, for the installer test.
- The server reports its own version to MCP clients; it was FastMCP's.
- The build checks that the packaged backend also works as a stdio MCP server.
- The RL page of the installed app no longer opens a PowerShell window when it reads the GPU.
- README and INSTALL start with the installer download. The license label now says MIT, as the
  LICENSE file does.

### The installer, built and tested (2026-12-24)
- The desktop app's backend has its own port, 11324 (`mujoco-mcp-native` in the fleet's port
  registry), so the installed app and the dev server on 11046 run side by side. Under
  `tauri dev` the app still uses 11046. A test keeps the app's parts on the same port.
- Model Editor: the handles to move, rotate and scale a body never appeared (three.js changed
  how they are added to a scene). They do now, and a drag changes the body's position.
- The app starts its backend only from `resources/`, and logs every reason it cannot start.
- `native/build.ps1`: installs from `bun.lock` instead of running npm, tests the backend on a
  free port instead of 11999, and no longer stops at a harmless warning in Windows PowerShell.
- Checked on Windows 11 beside a running dev server: silent install, all 18 pages, a live
  simulation, install over the running app, closing, and uninstall while running.

### The desktop app works (2026-12-23)
- Port 11046 at start: the app uses a healthy mujoco-mcp backend that is already running, ends
  only its own leftovers, and otherwise names the program holding the port in
  `backend-spawn.log`. The old "kill whatever holds the port" command never worked and is gone
  (it is forbidden fleet-wide), as is the admin step that could not be reached.
- Closing the app ends its whole backend. Before, only the launcher part was ended.
- The page asked itself, not the backend, for `/api/...` and always showed Offline in the app.
- The packaged backend crashed on import: the spec stripped package metadata `httpx2` needs.
  It now starts, and is 67 MB instead of 1 GB (torch is left out, so no RL training there).
- Simulations run in the packaged backend, which was not able to start its own sim runner.
  Its models and jobs are kept in `%LOCALAPPDATA%\com.sandraschi.mujoco-mcp`.
- A crash in the packaged backend or a sim goes to its log and ends the process; before, an
  "Unhandled exception in script" box kept it hanging.
- `native/build.ps1` checks that the packaged backend answers `/api/health` with MuJoCo.
- Checked on Windows 11 by starting the built app: normal start with a live humanoid sim, a
  hung leftover backend on the port, another program on the port, and a running dev backend.
  The installer itself was not built.

### Reads refused by Windows, and Windows checks (2026-12-22)
- `training_status` reported a healthy training run as unreadable when a poll landed on the
  instant the trainer replaces `rl_status.json`. It now reads again, as `get_state` does.
- The 3D viewer's stream skipped a state whose read was refused (for good, if it was the last
  one) and ended when the refusal hit the file's `stat`. It now reads again in both cases.
- `MUJOCO_LOG.TXT` is no longer tracked: MuJoCo appends to it on every test run.
- Checked on Windows 11 with an RTX 4090: `free_gpu`'s end action on a CUDA process (979 MiB
  freed, a system process refused), its Ollama unload step on one model, and `native_viewer`
  (open, close, reopen; closing the window by hand leaves the sim running).

### GPU panel and tools (2026-12-22)
- `gpu_status` and `free_gpu` (26 tools): see what holds the GPU and clear it before RL
  training. Unloads Ollama's models; ends a program only when its pid is named, it holds GPU
  memory, and it is not a system process, Ollama or one of this server's own.
- RL page: a GPU panel with free memory, the holders, "Unload" for Ollama and a two-click
  "End" per program.

### CUDA torch on Windows (2026-12-22)
- The `rl` group now names `torch` and takes it from PyTorch's CUDA 13.2 index on Windows
  (`[tool.uv.sources]`), where PyPI's wheel is CPU-only. Linux and macOS keep PyPI's wheel.
  `uv.lock` therefore holds two torch versions: PyPI's for Linux/macOS and the `+cu132`
  build for Windows.
- `fleet-start.config.ps1` syncs the `rl` group too, so a start no longer uninstalls it.

### Compose page in the webapp (2026-12-21)
- New page **Compose** (`/compose`): a top view of the scene where props and depot robots
  are added, dragged into place (5 cm snap) and edited (name, position, yaw, mass, colour,
  fixed, and each prop's own sizes). It builds through `compose_scene`, shows the result
  with any physics notes, starts the scene as a simulation and links to it in the 3D Viewer.
  A scene built earlier can be loaded back from the depot and rebuilt under its name.
- The 3D Viewer takes the job to show from the address: `/viewer?job=<id>`.
- `compose_scene`: an unnamed robot whose depot name is not a valid body name (`franka-panda`,
  `2link`) was refused; its default name is now cleaned up (`franka_panda_1`, `m2link1`).
- The map draws each robot at its real footprint: the convex outline of its geoms in the
  pose its file starts in, each geom counted by its bounding box (so a mesh counts as the
  box around it). A depot model used as the base is outlined behind the items, as one
  convex outline of everything in it. New backend route `GET /api/models/footprints`
  (outline and height per depot model, kept until the model's file changes).

### Props and composed scenes (2026-12-21)
- New tool `compose_scene(name, items, base="empty")`: builds a new depot model from a base
  plus props and depot robots, since a running sim cannot take new objects. Robots keep
  their joints, actuators and keyframes under a name prefix; their own floor, lights and
  sky are left out; the same robot can be placed more than once. The result is stored as a
  self-contained folder and runs with `start_sim`.
- New tool `list_props()`: nine parametric props (box, ball, cylinder, capsule, ramp,
  stairs, table, wall, hurdle). 24 tools.
- An empty scene takes the physics options of its first robot (attaching would otherwise
  drop them: the Go2 ships `impratio` 100 and an elliptic cone). Robots whose options differ
  from the scene's are listed in `notes`.
- Checked with the Menagerie Go2 and H1: each alone in a composed scene steps as in its own
  file (Go2 identical, H1 within 4e-6 over 1000 steps); a scene with two Go2, an H1 and every
  prop compiles, renders and stays finite. No webapp page for composing yet: the tools are
  reachable from an MCP client and the REST bridge.

### Native viewer (2026-12-21)
- New tool `native_viewer(job_id, action="open" | "close" | "status")`: opens MuJoCo's own
  desktop viewer window on a running sim, on the machine the server runs on. The window
  lives in the sim's runner process and is redrawn at up to 60 Hz. On a machine without a
  display the tool answers `unavailable` and the sim keeps running (MuJoCo's viewer would
  otherwise end the process). 22 tools.
- The 3D Viewer page has an "Open MuJoCo window" / "Close MuJoCo window" button for the
  selected job. It shows the reason when no window can be opened, and after a reload it
  still knows the window is open.
- Checked on Linux under a virtual display (Xvfb, software GL): open, draw, close, sim keeps
  stepping, through the tool and through the button in a headless browser. Not checked on
  Windows or with a real GPU.

### Follow-up pass (2026-12-20)
- **Jobs survive a backend restart**: `list_jobs` and `stop_sim` find runners by job folder
  (a job whose `state.json` is fresh counts as running), not only the in-memory table.
- **Deep links**: the backend serves `index.html` for webapp routes such as `/viewer` (they
  returned 404). `/mcp` without the trailing slash redirects to `/mcp/` (it returned 405).
- **URDF mesh references are fetched** (`package://`, relative and http paths) into the model
  folder and the staged URDF is pointed at them.
- **Viewer assets**: `GET /api/simulations/{job}/assets` replaces `/meshes`. One binary file
  (quantised vertices, served gzipped) carries meshes, height fields and textures; the Go2 went
  from 16.4 MB of JSON to 1.5 MB on the wire. Height fields are drawn; textures are drawn on
  planes and on meshes that carry texture coordinates. The camera ignores floors and bodies that
  have fallen out of the scene.
- **RL tasks**: `train_policy(reward="auto")` (new default) picks a per-robot task for the seeded
  models: cartpole, hopper, walker2d, ant and humanoid follow the Gymnasium v5 reward and
  termination definitions; `go2` and `h1` are basic forward-walking tasks (speed, alive bonus,
  control cost, fall detection), not tuned gaits. Other models fall back to `upright`.
- **Tool annotations reach clients**: they were passed under keys the protocol does not know
  (`readonly`), so no tool ever carried a hint. Now `readOnlyHint` / `destructiveHint`.
- **FastMCP `>=4.2,<5`** (was `>=3.4.4,<4`; MCP SDK 2.x). FastMCP 4 removed `ctx.sample`
  (MCP deprecated sampling, SEP-2577), so the five AI tools now go through one helper: local
  Ollama answers first, and only when it is down is the client's model borrowed (through the
  session on an older protocol, through an `InputRequiredResult` round trip on 2026-07-28).
  Before this fix the bump made them fall to Ollama on a swallowed
  `AttributeError`.
- RobotCraft's 6 s Go2 trot was re-measured against the real-time runner on MuJoCo 4.2:
  1.21 to 1.23 m, upright (tuned at 1.16 m on 3.9). No retune.

### MuJoCo 4.x and defect pass (2026-12-20)
- **MuJoCo `>=4.2,<5`** (was `>=3.2`, locked 3.9.0). Suite and live runs verified on 4.2.0.
- **Depot holds whole models**: `load_model`, the REST model routes, `discover_model` and
  `scripts/seed_depot.py` fetch the top-level file with its `<include>` files, meshes, textures
  and height fields into `models/<name>/`, compile it, and register it only if it compiles.
  Menagerie robots (Unitree H1, Go2) now load; before, only `scene.xml` was copied and the model
  crashed at `start_sim`. Depot names are validated (no path separators). Existing flat
  `models/<name>.xml` entries keep working.
- **`run_population` applies its sweeps**: `sweep.json` was written and never read, so every
  variant ran identical physics and no job ever finished. Each job now applies its variant
  (gravity, timestep, damping, friction, wind, density, viscosity), runs `duration` sim seconds
  and completes. An unknown parameter is refused. A crashed job is reported as crashed.
- **Real-time pacing**: the runner paces sim time against the wall clock (`speed`, default 1.0;
  0 = flat out). It used to sleep half a timestep per step, about 1.7x real time at 2 ms.
- **3D viewer**: MuJoCo's Z-up frame and (w, x, y, z) quaternions are converted (models lay on
  their side); real geoms and meshes are drawn instead of one sphere per body; the camera frames
  the model. The viewer socket pushes state at up to 30 Hz (it waited up to 5 s per update).
- **`train_policy` runs in the background** and returns a job id; new `training_status` tool.
  Rewards `upright`, `forward`, `still` replace `qpos[0] - |qvel[0]|`; actions are scaled to
  each actuator's ctrlrange; episodes are truncated, not terminated, at the step limit.
- **Rendering**: a missing GL context no longer kills a `render=True` job; frames are capped at
  the newest 200.
- **`state.json` is written atomically** (temp file + rename).
- Webapp: Population page polls until the jobs finish and offers the supported parameters; RL
  page polls training progress and has a reward selector. `bun test tests` added.
- Docs: tool count 21, depot layout, state fields (no contacts), URDF scope corrected.

### Hardening (assfix 2026-10-05, score 51 → 96)
- Launcher: reverted `fleet-start.config.ps1` regression (`UvicornTarget` back to
  `web_sota.backend.server:app`, `FrontendPort` back to 11047); fixed `mcpb-pack`
  recipe to pass `{{REPO_DIR}}` to `scripts/mcpb-pack.ps1` (was empty `$RepoRoot`)
- Backend: parent lifespan now enters the mounted MCP router lifespan (BUG-038 class);
  new `GET /api/status`, `GET /api/llm/discover|models|onboarding`,
  `POST /api/chat/stream` + `/api/llm/chat/stream` (SSE), `POST /api/shutdown`
  (all live-probed: 200s, stream ends `[DONE]`, shutdown exits the process)
- Webapp: `data-testid` coverage to ≥3 on Logging, Skills, Help, RLPlayground, ModelEditor
- Deleted 3 stale `.bak` files; reports in `reports/` + `docs/assess-reports/`
- Deferred: domain skill rebuild (`skillbuild mujoco-mcp` - runt + thin, tool count drift 14→20)

### Added (2026-09-02)
- Registered `nori_a3` in the model depot (`load_model`) — the real Nori A3 robot, expanded
  from Nori Robotics' own vendored `nori_description` xacro (see `norirobotics-mcp`
  CHANGELOG). Verified loading: 23 bodies, 45 joints/links, rendered and visually confirmed
  (both collision-primitive and full visual-mesh renders — MuJoCo's URDF importer drops
  `<visual>` mesh geometry by default, worked around with an embedded
  `<mujoco><compiler discardvisual="false"/></mujoco>` directive in the expanded URDF).


### Hardening (assfix 2026-07-31)
- CORS: explicit origins + unconditional Tailscale/LAN regex (was `["*"]` + Tauri-gated)
- New `GET /api/capabilities` endpoint + `shutdown_server(confirm)` MCP tool
- Health/diagnostics now report dynamic tool count (was hardcoded 14) and version 0.3.0
- Version aligned to 0.3.0 across pyproject, tauri.conf.json, plugin.json, mcpb manifest, glama.json (glama now lists all 20 tools)
- Docs: added `docs/DEVELOPMENT.md`, `docs/TROUBLESHOOTING.md`
- Chat is now skill-first: `buildSystemPrompt` loads `GET /api/skills` content on mount
- Dashboard: hero section with quick-start CTAs
- `_error_response()` helper with auto-logging + `logging.basicConfig` in `main()`
- justfile: added `fmt`, `mcpb-pack`, `build-native`, `cua-nsis-test`, `certify`
- Webapp switched to bun (`bun.lock` committed, `package-lock.json` removed); bootstrap uses `bun install`
- Test suite: coverage gate (30%) via pytest-cov; ruff/format/biome clean
- Session context injection: added `.opencode/skills/` and `.agents/skills/`; tool counts refreshed to 19 (20 with shutdown_server)
- MCPB prompts: system.md > 3000 words; `.mcpbignore` excludes `*.bak`
- CI: `astral-sh/setup-uv@v3` + `ruff format --check` step; renovate.json added

## 0.3.0 (2026-07-25)

### Real-Time 3D WebGL Viewer
- New **3D Viewer** page: Three.js live rendering of running simulations
- WebSocket endpoint `/ws/sim/{job_id}` streams body positions/orientations every 50ms
- `_sim_runner.py` now dumps `body_positions`, `body_orientations`, `body_parents` for scene reconstruction
- OrbitControls for camera, bone connections between parent/child bodies

### Trajectory Recorder + Timeline Playback
- New `record_trajectory` MCP tool — touch `record.signal` to start recording
- `list_trajectories` tool — query trajectory metadata
- Trajectory Viewer page with play/pause, range slider, frame counter
- REST endpoint `GET /api/trajectory/{job_id}` — returns full frame array + metadata

### Population Runner
- New `run_population` MCP tool — launch N parallel sims with parameter sweeps
- New `population_results` MCP tool — aggregate completion status and final states
- Population Runner page with model selection, sweep config, results table
- Generic `POST /api/mcp/{tool_name}` bridge routes frontend to MCP tools

### Gestural MJCF Editor
- New **Model Editor** page: add/delete bodies, set name/size/color/parent
- Three.js canvas with TransformControls (translate/rotate/scale)
- One-click MJCF XML export

### RL Training Playground
- New `train_policy` MCP tool — trains PPO/SAC via stable-baselines3
- New `rl_trainer.py` — Gymnasium MuJoCoEnv wrapper with configurable reward
- RL Playground page with algorithm/timestep selection, training status
- Optional dependency: `uv sync --extra rl` (stable-baselines3, sb3-contrib, tensorboard)

### Infrastructure
- WebSocket route `sim_ws.py` registered in backend
- Vite proxy configured for `/ws` → ws://127.0.0.1:11046
- Three.js (`three`, `@types/three`) added to webapp dependencies
- `websockets>=10` added to Python dependencies
- Sidebar grew to 12 entries: Dashboard, Simulations, **3D Viewer**, **Trajectory**, **Population**, **Editor**, **RL**, Models, Skills, Logging, LLM, Settings, Help

## 0.2.1 (2026-07-24)

### SOTA Provider Detection
- Replaced free-text LLM provider/model config with SOTA provider detection stack
- Settings page now probes Ollama (11434), LM Studio (1234), and vLLM (8000) in parallel on mount
- Per-provider status indicators (green Detected / gray Not found / pulse Probing)
- Provider dropdown populated only from detected providers
- Model dropdown populated from selected provider's model list
- Amber fallback prompt when no local LLM is detected
- Selection persisted to localStorage across sessions

### Backend
- `GET /api/llm/providers` now probes all 3 providers via `asyncio.gather` + `httpx.AsyncClient`
- `POST /api/llm/chat` routes to correct provider: Ollama `/api/generate`, LM Studio/vLLM `/v1/chat/completions`

### Fixes
- Created missing `web_sota/src/lib/api.ts` (fixed TS2307 crash in FloatingChat)
- Fixed TRY401 redundant exception arg in `state_machine.py`
- Fixed S110/S112 bare `except: pass/continue` — added logging
- Applied ruff format (8 files reformatted)
- Added `ruff` to dev dependencies

## 0.2.0 (2026-07-04)

This release brings the repo to full fleet certification bar: NSIS build pipeline, standard compliance, and rich web UI features.

### NSIS/Tauri Build Pipeline
- Created `run_server.py` — dual-transport entry point (HTTP when MUJOCO_MCP_PORT set, stdio otherwise)
- Created `mujoco-mcp-backend.spec` — PyInstaller spec with strip=False, upx=False, noarchive=True
- Fixed `tauri.conf.json`: frontendDist path, CSP port, bundled .env.example instead of .env
- Fixed `backend.rs`: port 10700→11046, hardened free_port() with multi-layer kill loop
- Fixed `build.ps1`: entry-point gate, frozen binary smoke test, size gate (>= 5 MB)
- Created `.env.example` — safe template for user credentials

### Standard Compliance
- Added tool annotations (READ_ONLY / MUTATING) to all 14 tools
- Added `## Return Format` and `## Examples` docstrings to all sim tools
- Created `glama.json` for Glama MCP registry
- Created `llms-full.txt` — comprehensive LLM documentation
- Added `prefab-ui>=0.14.0` to core dependencies
- Added `GET /api/v1/diagnostics` endpoint for CUA smoke testing
- Fixed `/api/health` to return standard fleet format (version, uptime_seconds, tool_count)
- Added CORS origins for Tauri WebView (tauri://localhost)

### Web Dashboard Improvements
- Ctrl+Scroll zoom with localStorage persistence (`useZoom` hook)
- `backend-status` Tauri event listener + "Restart Backend" button
- Exponential backoff health polling in Dashboard
- Chat personality selector (4 personalities: Research Assistant, Expert Reviewer, Quick Summarizer, Custom)
- Chat history persistence in localStorage (100-msg cap)
- Export .txt and Clear buttons on LLM page
- Skills page with REST endpoint (`GET /api/skills`, `GET /api/skills/{name}`)
- Added `/mcp` proxy in Vite config
- `data-testid` attributes on Dashboard, sidebar, LLM page
- `color-scheme: dark` CSS for native form controls

### Repository
- Fixed pre-existing TypeScript gate failures (installed @types/react/@types/react-dom)
- Fixed pre-existing ruff warnings (ambiguous variable l, deprecated regex→pattern)
- Cleaned up stale .bak file
- MCPB bundle: `dist/mujoco-mcp-v0.2.0.mcpb` (27.7 KB, 12 files)
- Prefab UI cards: `show_sim_status_card`, `show_models_card`, `show_jobs_card`
- MCP resources: `skill://{name}` for skill content via MCP protocol
- Prompt templates: `debug_crashed_sim`, `tune_control_policy`, `compare_two_models`
- Session context injection: `.claude-plugin/`, `.cursorrules`, `.windsurfrules`, `.github/copilot-instructions.md`
- Biome JS/TS linting config (`web_sota/biome.json`) with CI integration
- `scripts/install-mcp-clients.ps1` — registers MCP URL in Cursor and Claude Desktop
- Pre-commit config (`.pre-commit-config.yaml` with ruff)
- Dockerfile + docker-compose.yml for containerized deployment
- CI improvements: push/PR triggers, tsc --noEmit + biome + vite build steps
- nightly schedule (06:00 UTC), ty job with continue-on-error
- Help.tsx dark theme fix (24 light-mode classes → dark equivalents)
- Models page backend routes (GET /api/models, POST /api/models/load, POST /api/models/seed)
- MuJoCo Menagerie browser: GET /api/menagerie (GitHub API), POST /api/menagerie/load, frontend tab with search + download
- Unitree H1 and Go2 added to seed script
- starrt.ps1 frontend launch fix (cmd.exe /c for npx.cmd)
- Updated README, CHANGELOG, PRD, projects page, STATUS.md, TODO.md
- 22 pytest tests passing, tsc --noEmit clean, Vite build clean, Biome check clean

## 0.2.0-alpha (2026-06-11)

- Initial release: 14 MCP tools (9 sim + 5 AI)
- Sim tools: sim_status, load_model, start_sim, stop_sim, get_state, apply_control, list_models, list_jobs, export_frame
- AI tools: agentic_sim_workflow, natural_language_control, analyze_sim_state, analyze_sim_logs, discover_model
- State machine reference implementation: SimState enum (8 states), SimJob dataclass, 7 transition helpers (loaded/starting/running/stopping/stopped/crashed/reset), guard assertions, lifecycle callbacks
- Web dashboard (7 pages): Dashboard, Simulations, Models, Model Detail, Logging, LLM, Help
- 22 pytest unit tests (sim lifecycle, model depot, AI fallbacks, state transitions)
- 6 Playwright e2e tests (health, frontend load, console errors, nav, LLM page, help tabs)
- GitHub CI with ruff lint + pytest on push/PR
- docs/ARCHITECTURE.md — full system design doc
- docs/MUJOCO_VS_OTHERS.md — comparison with Gazebo, Isaac Sim, PyBullet
- PRD.md, CHANGELOG.md, AGENTS.md, CLAUDE.md
- Fleet-standard port registration (11046/11047)
- llms.txt / llms-full.txt for Claude Desktop discovery
- start.ps1, start.bat, justfile, pyproject.toml
- Tauri native app scaffolding (future)
