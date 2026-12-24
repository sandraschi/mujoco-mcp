# mujoco-mcp — Status

**Version:** 0.4.0
**Updated:** 2026-12-24

## Build Gates

| Gate | Status |
|------|--------|
| `ruff check src/ web_sota/backend/` | ✅ 0 errors |
| `ruff format --check` | ✅ clean |
| `tsc --noEmit` | ✅ 0 errors |
| `uv run pytest tests/ -q` | ✅ 261 pass, 2 skipped (Linux-only) on Windows 11, 2026-12-24 |
| `bun test tests` (web_sota) | ✅ 91 pass (2026-12-24) |
| `bun run build` (Vite) | ✅ built, CSS 24.3 kB (Tailwind active) |
| `bunx @biomejs/biome check src/` | ✅ clean |

## Fleet Standards Compliance

| Standard | Status | Notes |
|----------|--------|-------|
| Port registration (11046/11047, installed app 11324) | ✅ | In WEBAPP_PORTS.md |
| Tool annotations (READ_ONLY/MUTATING) | ✅ | All 26 tools |
| Docstrings (Return Format + Examples) | ✅ | All tools |
| `glama.json` | ✅ | Root |
| `llms.txt` + `llms-full.txt` | ✅ | Root |
| `prefab-ui` dependency | ✅ | In pyproject.toml |
| `justfile` with recipes | ✅ | 10 recipes |
| `start.ps1` + `start.bat` | ✅ | Port zombie clearing, health poll, browser open |
| Health API (`/api/health`) | ✅ | Fleet format (version, uptime, tool_count) |
| Diagnostics API (`/api/v1/diagnostics`) | ✅ | Tools, system info, errors |
| Tauri CORS origins | ✅ | tauri://localhost, http/s://tauri.localhost |
| NSIS build pipeline | ✅ | build.ps1 with all gates; see BUILD_LOG.md |
| NSIS hooks (PREINSTALL/PREUNINSTALL) | ✅ | Kill both processes |
| CUA smoke test | ✅ | `scripts/cua-smoke.py`, template version 20 |
| `backend.rs` free_port() | ✅ | Uses a healthy backend, ends only our own leftovers, names any other holder |
| Web zoom (Ctrl+Scroll) | ✅ | use-zoom.ts hook |
| `backend-status` event listener | ✅ | Dashboard |
| Exponential backoff health polling | ✅ | Dashboard |
| Chat personality selector | ✅ | 4 personalities |
| Chat history persistence | ✅ | localStorage, 100-msg cap |
| Skills page | ✅ | REST + frontend |
| `data-testid` attributes | ✅ | Dashboard, sidebar, LLM page |
| Dark theme (`color-scheme: dark`) | ✅ | CSS + Tailwind v4 |
| Vite `/mcp` proxy | ✅ | Dev proxy |
| `@tauri-apps/api` | ✅ | In package.json + installed |
| MCPB bundle | ✅ | `mujoco-mcp-0.4.0.mcpb`, starts through uv, checked from a clean unpack |
| `AGENTS.md` / `CLAUDE.md` | ✅ | Agent context files |
| `.env.example` | ✅ | Root, bundled in NSIS |
| `PRD.md` / `CHANGELOG.md` | ✅ | Updated to 0.2.0 |
| Session context injection | ✅ | `.claude-plugin/`, `.cursorrules`, `.windsurfrules`, copilot-instructions.md, `.opencode/skills/`, `.agents/skills/` |
| MCP resources (`skill://{name}`) | ✅ | Skills exposed via MCP protocol |
| MCP prompt templates | ✅ | debug_crashed_sim, tune_control_policy, compare_two_models |
| Prefab UI cards | ✅ | show_sim_status_card, show_models_card, show_jobs_card |
| `install-mcp-clients.ps1` | ❌ | Not in the installer: it registers no AI client. The script is an old version, the fleet's current one is in mcp-central-docs |
| Biome JS/TS linting | ✅ | Config in web_sota/biome.json, runs in CI |
| Pre-commit config | ✅ | `.pre-commit-config.yaml` with ruff |
| Docker support | ✅ | Dockerfile + docker-compose.yml |
| CI on push/PR | ✅ | tsc + biome + vite build added |

## Known Gaps

| Issue | Severity | Notes |
|-------|----------|-------|
| RL tasks for Go2 and H1 are basic | Low | Forward speed, alive bonus, control cost and fall detection; trained only for a few thousand steps here, no tuned gait. Models outside the seeded set fall back to generic rewards |
| Viewer textures are partial | Low | Drawn on planes and on meshes with texture coordinates; not on primitives, no cube maps, no flex or skin geoms |
| AI tools need Ollama or a lending client | Low | Local Ollama (127.0.0.1:11434) answers first. With Ollama down, a client that offers sampling is asked (both protocol eras; tested with the FastMCP 4 client and a raw 2025-06-18 client, not against Claude Desktop, Cursor or OpenCode, and Claude Desktop ignored round-trip requests when probed 2026-08-02). `agentic_sim_workflow` returns a plan as text, it does not run tools |
