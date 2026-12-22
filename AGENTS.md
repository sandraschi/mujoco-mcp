# mujoco-mcp — Agent Context

## What this is
General-purpose MuJoCo physics simulation via MCP. 26 tools (12 sim + 5 AI + 2 trajectory + 2 population + 2 RL + 2 GPU + 1 server).
State machine reference implementation (SimState/SimJob pattern). Three.js 3D viewer, WebSocket streaming.

## Key paths
- `src/mujoco_mcp/server.py` — all 19 MCP tools
- `src/mujoco_mcp/_sim_runner.py` — background sim subprocess (body positions in state.json)
- `src/mujoco_mcp/rl_trainer.py` — optional stable-baselines3 Gymnasium wrapper
- `src/mujoco_mcp/state_machine.py` — SimState enum, SimJob dataclass
- `src/mujoco_mcp/responses.py` — response invariant (success never carries an error; failure always does)
- `web_sota/backend/server.py` — FastAPI backend (port 11046), WebSocket /ws/sim/
- `web_sota/backend/routes/sim_ws.py` — WebSocket state streaming endpoint
- `web_sota/src/lib/sim-renderer.ts` — Three.js scene builder
- `web_sota/src/pages/Viewer3D.tsx` — 3D Viewer (live sim)
- `web_sota/src/pages/TrajectoryViewer.tsx` — Trajectory playback
- `web_sota/src/pages/PopulationViewer.tsx` — Parameter sweep launcher
- `web_sota/src/pages/ModelEditor.tsx` — MJCF editor (add/delete bodies, export)
- `web_sota/src/pages/RLPlayground.tsx` — PPO/SAC training UI
- `models/` — loaded MJCF model depot
- `jobs/` — sim job state files

## Commands
- `uv run python -m mujoco_mcp` — start MCP stdio
- `.\start.ps1` — full web dashboard (12 pages)
- `uv run pytest tests/ -q` — run tests
- `npx playwright test` — e2e tests (from web_sota/)
- `uv sync --group rl` — install RL extras (stable-baselines3)
- `just lint` — ruff check
- `.\mcpb\pack.ps1` — rebuild MCPB bundle

## New v0.3.0 tools
- `record_trajectory` / `list_trajectories` — record and inspect sim trajectories
- `run_population` / `population_results` — parallel param sweeps
- `train_policy` / `training_status` — PPO/SAC training as a background job (requires `uv sync --group rl`)
- `POST /api/mcp/{tool_name}` — REST bridge for frontend MCP tool calling

## Gotchas
- Sim runs as subprocess for crash isolation
- State sync via JSON files (state.json, control.json, stop.signal)
- Body positions/orientations now in state.json for 3D rendering
- `native_viewer` opens MuJoCo's desktop viewer inside the runner (`viewer_open.signal` / `viewer_close.signal`, answer in `viewer.json`). Without a display MuJoCo's viewer ends the process instead of raising, so the runner checks `glfw.init()` first — keep that check
- Recording trajectory: `record_trajectory` drops `record.signal`; the runner then writes `trajectory.meta.json` (model identity + `expected_start`) and APPENDS to `trajectory.jsonl` until the sim stops. Frame 0 is `expected_start`, so the binding is exact. `list_trajectories` returns an `integrity` block — check it before trusting a recording. Do not use `write_text()` for the append; it truncates the file to one frame.
- RL training requires `uv sync --group rl` (huge install: torch). It runs in its own process (`rl_trainer.py`) and reports through `jobs/<id>/rl_status.json`; `reward="auto"` picks a per-robot task for the seeded models (`TASKS` in `rl_trainer.py`), other models get the generic `upright` / `forward` / `still`
- Depot: a model lives in `models/<name>/` under its original file names, with its includes and assets, and is compiled before it is registered (`model_fetch.py`). Never write a model to `models/<name>.xml` directly: Menagerie scenes include other files
- The runner paces sim time to the wall clock (`--speed`, default 1.0; 0 = flat out) and writes `state.json` by temp file + rename. Population jobs run `--duration` sim seconds at speed 0 with their variant from `sweep.json`
- 3D viewer: MuJoCo is Z-up with (w, x, y, z) quaternions; all conversion lives in `web_sota/src/lib/mj-scene.ts` (tested by `bun test tests`). Geoms come from `metadata.json`, meshes, height fields and textures from the binary `GET /api/simulations/{job}/assets` (`viewer_assets.py` writes it, `mj-assets.ts` reads it; `tests/fixtures/viewer_assets.bin` is shared by both test suites)
- WebSocket endpoint is /ws/sim/{job_id}
- Offscreen rendering requires mujoco.Renderer (EGL/OSMesa on headless Linux)
- AI tools go through `_ask_llm` in `server.py` (FastMCP 4 has no `ctx.sample`; MCP deprecated sampling, SEP-2577). Local Ollama answers first. Only when Ollama is down is the client's model borrowed: `ctx.session.create_message` on a pre-2026-07-28 connection, `InputRequiredResult` / `ctx.input_responses` on a current one (the tool then runs twice, so keep everything before `_ask_llm` free of side effects)


## Fleet rules: line endings and branches

- Line endings are LF only (UTF-8, no BOM); only `.bat` and `.cmd` keep CRLF. The repo's
  `.gitattributes` (`* text=auto eol=lf`) and `.editorconfig` enforce this; do not remove or
  loosen them. If a tool wrote CRLF, convert your own files back to LF before committing, and
  never commit a whole-file line-ending diff.
- One trunk: work on the default branch. Do not leave `agent/*`, feature or WIP branches behind.
  If a risky change needs isolation, use a short-lived branch or worktree, rebase it onto the
  trunk, merge it and delete it before you finish.
- Before pushing, `git fetch` and rebase onto the remote trunk. Never force-push the trunk.
- Full rules: `mcp-central-docs/templates/agent_kit/AGENTS.md` and
  `mcp-central-docs/standards/GIT_AND_GITHUB.md`.
