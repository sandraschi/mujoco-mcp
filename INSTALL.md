# Install — mujoco-mcp

> **First time?** Complete [docs/ONBOARDING.md](docs/ONBOARDING.md) before expecting live MuJoCo calls — it explains wrappee, costs, and the `mujoco_available: false` → MOCK → live flow.

## Requirements

- **Python 3.11+** + `uv` (`pip install uv` or `winget install --id=astral-sh.uv`)
- **Node 20+ + bun** (`https://bun.sh`) — only for dashboard dev
- **MuJoCo `>=4.2,<5`** — pip wheel, installed by `uv sync` (Windows may need MSVC Build Tools — see ONBOARDING Pitfalls)

## Option A - Windows installer (recommended)

1. Download `mujoco-mcp-<version>-setup.exe` from the
   [latest release](https://github.com/sandraschi/mujoco-mcp/releases/latest).
2. Run it. It is not code-signed, so Windows may show "Windows protected your PC":
   choose **More info > Run anyway**. It installs for your user only, without admin rights.
   `SHA256SUMS.txt` on the release page has the file's checksum.
3. Open **Mujoco MCP** from the Start menu. The first start takes up to half a minute.

None of the requirements above are needed: Python and MuJoCo are inside. The app's backend uses
port 11324. Models, jobs and logs are in `%LOCALAPPDATA%\com.sandraschi.mujoco-mcp`; uninstalling
keeps them. RL training needs Option C.

## Option B - MCPB bundle (Claude Desktop, tools only)

1. Install `uv` (see Requirements).
2. Download `mujoco-mcp-<version>.mcpb` from the same release page and open it with Claude Desktop
   (Settings > Extensions).

The first start downloads the Python packages, MuJoCo included, and can take a minute or more. If
Claude reports that the server did not start, turn the extension off and on again.
Models and jobs are kept inside the extension's folder.

`mcpb/.mcpbignore` keeps `.venv`, `web_sota`, `native`, `jobs`, `models`, `data` out of the bundle.
A running backend can also be reached with `mcp-remote http://127.0.0.1:11046/mcp`.

## Option C - Source (development)

```powershell
git clone https://github.com/sandraschi/mujoco-mcp
cd mujoco-mcp
uv sync
uv run python -m mujoco_mcp              # stdio MCP — dies on disconnect, correct for Claude Desktop
# or
.\start.ps1                               # FastAPI 11046 + Vite 11047 (checks ports, uses fleet-start.config.ps1)
```

Verify (also the ONBOARDING Sanity check):
```powershell
uv run python -c "from mujoco_mcp.server import sim_status; print(sim_status())"
curl http://127.0.0.1:11046/health
```

## Option D — Docker

```powershell
docker compose up --build        # backend 11046, frontend 11047
```

## Verify

```powershell
just ci                          # ruff + format --check + pytest (22, 30% cov) + tsc + biome + pyright
.\start.ps1 -Headless            # backend only
uv run pytest tests/ -q
curl http://127.0.0.1:11046/api/capabilities | jq .tools
```

Troubleshooting: `docs/TROUBLESHOOTING.md`, `docs/CONFIGURATION.md` (env, ports, Vite proxy), `native/BUILD_LOG.md` for NSIS pitfalls.
