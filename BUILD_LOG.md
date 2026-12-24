# Build log

Installer builds (`just build-native`), newest first: what failed, why, and the fix.

## 2026-12-24 - 0.4.0, first release with an installer

Files: `mujoco-mcp-0.4.0-setup.exe` and `mujoco-mcp-0.4.0.mcpb`, built from the tagged commit. Sizes
and checksums are on the release page, the smoke test result is in `cua-reports/` (not in git).

| Problem | Cause | Fix |
|---|---|---|
| The `.mcpb` could not start on a PC without the Python packages | Its manifest ran plain `python` | It runs `uv run --no-dev`; checked with an MCP handshake from a clean unpack |
| `mcpb/pack.ps1` stopped at its launch check | `server.py` uses relative imports and cannot be run as a file | The manifest names `__main__.py` |
| `pyproject.toml` was on the bundle's old ignore list | `mcpb/.mcpbignore` was out of step with the repo's | Synced by `pack.ps1` |
| The smoke test was version 13, without the packages it needs | Never updated | Version 20, packages added for Windows, `GET /api/v1/request-log` for its proof |
| The packaged backend was never checked as a stdio server | No such step | `scripts/smoke_stdio.py`, run by `native/build.ps1` |
| A PowerShell window opened over the RL page, found by the smoke test | The packaged backend has no console, so Windows gives one to each program it starts | `CREATE_NO_WINDOW` in `gpu.py`; the first 0.4.0 build was not released |

## 2026-12-24 - 0.3.0, first installer since the desktop app was repaired

Result: `Mujoco MCP_0.3.0_x64-setup.exe`, 66 MB, built in about 4 minutes. Not released.

| Problem | Cause | Fix |
|---|---|---|
| PyInstaller ended with `MemoryError` | The PC had almost no commit memory left; tests ran at the same time | Built with memory free. Nothing to fix here |
| Installed app would share port 11046 with the dev server | No own port claimed | 11324, `mujoco-mcp-native` in WEBAPP_PORTS.md |
| Smoke check used the fixed port 11999, which other repos use too | Copied from the template | A free port picked by the system |
| `npm install` in a repo locked with bun, its errors hidden | Copied from the template | `bun install --frozen-lockfile`, a failure stops the build |
| Model Editor logged an error on opening, its move handles were missing | three.js: `TransformControls` is added through `getHelper()` | `web_sota/src/pages/ModelEditor.tsx` |

Audited against sections A-J of `TAURI_PRODUCTION_PITFALLS.md` in mcp-central-docs before the build.

Installer test, beside a running dev server: silent install, backend healthy on 11324 in about
9 s and listening on 127.0.0.1 only, all 18 pages without errors, humanoid simulation live in the
viewer, install over the running app, closing the window (no processes left), uninstall while
running (no files, shortcuts or registry entry left). The app was driven through WebView2's
debugging port, not with the fleet's mouse-driven `scripts/cua-smoke.py` (version 13 here, 20 in
the template), which the fleet requires before a release.

Uninstalling keeps `%LOCALAPPDATA%\com.sandraschi.mujoco-mcp` (models, jobs, logs).
