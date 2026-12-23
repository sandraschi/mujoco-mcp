"""PyInstaller entry point — dual transport (stdio or HTTP).

Detects MUJOCO_MCP_PORT env var set by Tauri spawn:
  - If set → HTTP mode via uvicorn on the FastAPI app
  - If not → stdio mode via the MCP server's main()

When packaged it also runs the simulation runner: the server starts sims with
``sys.executable _sim_runner.py ...``, and there sys.executable is this program.
"""

import os
import sys

# A windowed exe started without stdio handles has None here, and uvicorn's logging then
# fails on isatty() (mcp-central-docs BUG-108).
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, "w"))  # noqa: SIM115 - lives as long as the process

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))


def main() -> None:
    if len(sys.argv) > 1 and os.path.basename(sys.argv[1]) == "_sim_runner.py":
        import runpy

        sys.argv = sys.argv[1:]
        sys.path.insert(0, os.path.dirname(sys.argv[0]))
        runpy.run_path(sys.argv[0], run_name="__main__")
        return

    port = os.environ.get("MUJOCO_MCP_PORT") or os.environ.get("MCP_PORT")
    if port:
        host = os.environ.get("MUJOCO_MCP_HOST", "127.0.0.1")
        import uvicorn

        from web_sota.backend.server import app

        uvicorn.run(app, host=host, port=int(port), log_level="info")
    else:
        from mujoco_mcp.server import main as serve_stdio

        serve_stdio()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Left to PyInstaller, a windowed exe shows an error box and hangs until it is closed.
        import traceback

        traceback.print_exc()
        sys.exit(1)
