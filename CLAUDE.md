# mujoco-mcp — Agent Context

## What this is
General-purpose MuJoCo physics simulation via MCP. Load any MJCF/XML model,
control it, monitor state — all through MCP tools. 26 tools total (12 sim + 5 AI + 2 trajectory + 2 population + 2 RL + 2 GPU + 1 server).

## Key paths
- `src/mujoco_mcp/server.py` — the MCP tools
- `src/mujoco_mcp/model_fetch.py` — fetches a model with its includes/meshes into `models/<name>/` and compiles it
- `src/mujoco_mcp/scene_compose.py` — props and `compose_scene`: builds a new model from a base, props and depot robots (MjSpec)
- `src/mujoco_mcp/_sim_runner.py` — background sim subprocess
- `web_sota/backend/server.py` — FastAPI backend (port 11046)
- `web_sota/src/` — React frontend (port 11047)
- `web_sota/src/pages/Compose.tsx` + `web_sota/src/lib/compose.ts` — the scene composer page; its logic (drafts, footprints, request building) is in the lib and tested with bun
- `src/mujoco_mcp/gpu.py` — `gpu_status` / `free_gpu`: what holds the GPU, unloading Ollama models, ending named programs (never system processes or our own)
- `web_sota/src/components/GpuPanel.tsx` + `web_sota/src/lib/gpu.ts` — the GPU panel on the RL page
- `models/` — loaded MJCF model depot
- `jobs/` — sim job state/control dirs

## Commands
- `uv run pytest tests/ -q` — unit tests
- `bun test tests` — viewer scene tests (from web_sota/)
- `npx playwright test` — e2e tests (from web_sota/)
- `ruff check src/ web_sota/backend/` — lint
- `uv run python -m mujoco_mcp` — start MCP stdio
- `.\web_sota\start.ps1` — full web dashboard

## Gotchas
- Sim runs as subprocess for isolation (crash-safe)
- State sync via JSON files (state.json, control.json, stop.signal); state.json is written atomically
- The runner is paced to real time (`--speed`); MuJoCo pin is `>=4.2,<5`
- Offscreen rendering uses mujoco.Renderer — requires EGL or OSMesa on headless
- `native_viewer` opens MuJoCo's desktop viewer inside the runner (`viewer_open.signal` / `viewer_close.signal`, answer in `viewer.json`). Without a display MuJoCo's viewer ends the process instead of raising, so the runner checks `glfw.init()` first — keep that check
- AI tools use `_ask_llm`: local Ollama first; if it is down, the client's model when it offers sampling (session call on old protocols, `InputRequiredResult` round trip on 2026-07-28). FastMCP 4 has no `ctx.sample`
