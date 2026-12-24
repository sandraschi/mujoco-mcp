"""FastAPI backend for the mujoco-mcp web dashboard."""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from mujoco_mcp.server import _SKILLS_DIR, VERSION, mcp, sim_status
from mujoco_mcp.server import JOBS_DIR as _JOBS_DIR
from web_sota.backend.log_buffer import activity_log
from web_sota.backend.request_log import REQUEST_LOG_PATH, RequestLog
from web_sota.backend.routes.ai import router as ai_router
from web_sota.backend.routes.logging import router as logging_router
from web_sota.backend.routes.models import router as models_router
from web_sota.backend.routes.sim_ws import router as sim_ws_router

_server_start_time = time.time()


async def _tool_names() -> list[str]:
    try:
        tools = await mcp._list_tools()
        return sorted(t.name for t in tools)
    except Exception:  # noqa: BLE001 - fall back to empty list on introspection failure
        return []


_mcp_app = mcp.http_app(path="/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.activity_log = activity_log
    log_dir = _JOBS_DIR.parent / "logs"
    log_dir.mkdir(exist_ok=True)
    activity_log.start_file_watch(log_dir / "server.log")
    activity_log.info("server", "Server started")
    # Enter the mounted MCP sub-app lifespan so its session manager starts.
    # Without this, real HTTP clients hit BUG-038 (Session terminated).
    async with _mcp_app.router.lifespan_context(_mcp_app):
        yield
    activity_log.info("server", "Server stopped")


app = FastAPI(title="mujoco-mcp", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:11046",
        "http://127.0.0.1:11046",
        "http://localhost:11047",
        "http://127.0.0.1:11047",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    ],
    allow_origin_regex=r"https?://(?:[a-zA-Z0-9-]+\.ts\.net|.*?\.tail-[a-f0-9]+\.ts\.net|tauri\.localhost|localhost|127\.0\.0\.1|192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|100\.\d{1,3}\.\d{1,3}\.\d{1,3})(?::\d+)?$|^tauri://localhost$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(RequestLog)

app.include_router(ai_router)
app.include_router(logging_router)
app.include_router(models_router)
app.include_router(sim_ws_router)


@app.get("/health")
@app.get("/api/health")
async def health():
    status = sim_status()
    tool_names = await _tool_names()
    return {
        "status": "ok" if status.get("mujoco_available") else "degraded",
        "server": "mujoco-mcp",
        "version": VERSION,
        "uptime_seconds": int(time.time() - _server_start_time),
        "tool_count": len(tool_names),
        **status,
    }


@app.get("/api/capabilities")
async def capabilities():
    status = sim_status()
    tool_names = await _tool_names()
    return {
        "name": "mujoco-mcp",
        "version": VERSION,
        "transport": ["stdio", "http"],
        "tools": tool_names,
        "features": {
            "prefab_cards": True,
            "skills": _SKILLS_DIR.is_dir(),
            "llm_providers": ["ollama", "lm-studio", "vllm"],
            "websocket_streaming": True,
        },
        "state": "ok" if status.get("mujoco_available") else "degraded",
    }


@app.get("/api/v1/diagnostics")
async def diagnostics():
    status = sim_status()
    tool_names = await _tool_names()
    return {
        "status": "ok" if status.get("mujoco_available") else "degraded",
        "server": "mujoco-mcp",
        "version": VERSION,
        "uptime_seconds": int(time.time() - _server_start_time),
        "tool_count": len(tool_names),
        "tools": [{"name": n} for n in tool_names],
        "system": {"windows": sys.platform == "win32"},
        "errors": [],
    }


@app.get(REQUEST_LOG_PATH)
async def request_log():
    return {"count": RequestLog.count, "requests": list(RequestLog.entries)}


@app.get("/api/status")
async def status():
    status = sim_status()
    tool_names = await _tool_names()
    return {
        "status": "ok" if status.get("mujoco_available") else "degraded",
        "server": "mujoco-mcp",
        "version": VERSION,
        "uptime_seconds": int(time.time() - _server_start_time),
        "tool_count": len(tool_names),
        "tools": tool_names,
        "mujoco_available": status.get("mujoco_available"),
        "active_jobs": status.get("active_jobs"),
    }


@app.get("/api/jobs")
async def api_jobs():
    from mujoco_mcp.server import list_jobs

    return list_jobs()


# Compatibility aliases for Simulations page (legacy REST surface)
@app.get("/api/simulations")
async def api_simulations_alias():
    from mujoco_mcp.server import list_jobs

    return list_jobs()


@app.post("/api/simulations/start")
async def api_simulations_start(body: dict):
    import asyncio

    from mujoco_mcp.server import start_sim

    model_name = body.get("model_name") or body.get("modelName") or ""
    headless = body.get("headless", True)
    render = body.get("render", False)
    speed = float(body.get("speed", 1.0))
    if not model_name:
        return {"success": False, "error": "model_name required"}
    return await asyncio.to_thread(start_sim, model_name, headless, render, speed)


@app.post("/api/simulations/stop")
async def api_simulations_stop(body: dict):
    import asyncio

    from mujoco_mcp.server import stop_sim

    job_id = body.get("job_id") or body.get("jobId") or ""
    if not job_id:
        return {"success": False, "error": "job_id required"}
    if asyncio.iscoroutinefunction(stop_sim):
        return await stop_sim(job_id=job_id)
    return await asyncio.to_thread(stop_sim, job_id)


@app.get("/api/simulations/{job_id}/state")
async def api_simulation_state(job_id: str):
    import asyncio

    from mujoco_mcp.server import get_state

    if asyncio.iscoroutinefunction(get_state):
        return await get_state(job_id=job_id)
    return await asyncio.to_thread(get_state, job_id)


@app.get("/api/simulations/{job_id}/assets")
async def api_simulation_assets(job_id: str, request: Request):
    """Meshes, height fields and textures of a job's model (binary, see viewer_assets.py).

    Gzipped once per job for clients that accept it (only this route: compressing every
    response would buffer the chat event streams).
    """
    import asyncio
    import gzip
    import re

    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    path = _JOBS_DIR / job_id / "assets.bin"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id) or ".." in job_id or not path.is_file():
        raise HTTPException(status_code=404, detail=f"No viewer assets for job '{job_id}'")
    if "gzip" in request.headers.get("accept-encoding", ""):
        packed = path.with_name("assets.bin.gz")
        if not packed.exists():
            data = await asyncio.to_thread(lambda: gzip.compress(path.read_bytes(), 6))
            tmp = packed.with_name(f"{packed.name}.{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, packed)
        return FileResponse(
            packed,
            media_type="application/octet-stream",
            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return FileResponse(path, media_type="application/octet-stream")


# Settings — session-scoped (backed by on-disk if needed later)
_settings_cache: dict = {}


@app.get("/api/settings")
async def api_settings_get():
    return {
        "settings": _settings_cache,
        "model_dir": str(_JOBS_DIR.parent / "models"),
        "jobs_dir": str(_JOBS_DIR),
    }


@app.post("/api/settings")
async def api_settings_post(body: dict):
    _settings_cache.update(body)
    return {"success": True, "settings": _settings_cache}


@app.post("/api/mcp/{tool_name}")
async def mcp_tool_bridge(tool_name: str, body: dict):
    import asyncio
    import importlib

    mod = importlib.import_module("mujoco_mcp.server")
    fn = getattr(mod, tool_name, None)
    if not fn:
        return {"error": f"Tool '{tool_name}' not found"}
    try:
        if asyncio.iscoroutinefunction(fn):
            result = await fn(**body)
        else:
            result = await asyncio.to_thread(fn, **body)
        return result
    except Exception as e:  # noqa: BLE001 — MCP tool bridge returns errors to client
        return {"error": str(e)}


@app.get("/api/trajectory/{job_id}")
async def api_trajectory(job_id: str):
    traj_path = _JOBS_DIR / job_id / "trajectory.jsonl"
    meta_path = _JOBS_DIR / job_id / "metadata.json"
    if not traj_path.exists():
        return {"frames": [], "has_trajectory": False}
    frames = []
    for line in traj_path.read_text(encoding="utf-8").strip().split("\n"):
        try:
            frames.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    meta = None
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
    return {
        "frames": frames,
        "meta": meta,
        "has_trajectory": True,
        "count": len(frames),
    }


@app.get("/api/skills")
async def list_skills():
    if not _SKILLS_DIR.is_dir():
        return {"skills": []}
    skills = []
    for d in _SKILLS_DIR.iterdir():
        if d.is_dir() and (d / "SKILL.md").exists():
            skills.append({"name": d.name, "title": d.name.replace("-", " ").title()})
    return {"skills": skills}


@app.get("/api/skills/{skill_name}")
async def get_skill(skill_name: str):
    skill_path = _SKILLS_DIR / skill_name / "SKILL.md"
    if skill_path.exists():
        return {"name": skill_name, "content": skill_path.read_text(encoding="utf-8")}
    return {"error": "Skill not found"}, 404


@app.get("/api/llm/providers")
async def llm_providers():
    import asyncio

    import httpx

    PROBES = {
        "ollama": (
            "http://127.0.0.1:11434/api/tags",
            lambda d: [{"name": m["name"]} for m in d.get("models", [])],
        ),
        "lm-studio": (
            "http://127.0.0.1:1234/v1/models",
            lambda d: [{"name": m["id"]} for m in d.get("data", [])],
        ),
        "vllm": (
            "http://127.0.0.1:8000/v1/models",
            lambda d: [{"name": m["id"]} for m in d.get("data", [])],
        ),
    }

    async def probe(name: str, url: str, parser) -> dict:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(url)
                r.raise_for_status()
                models = parser(r.json())
                return {"name": name, "status": "detected", "models": models}
        except Exception:  # noqa: BLE001 — provider probe, not_found on any failure
            return {"name": name, "status": "not_found", "models": []}

    results = await asyncio.gather(*[probe(n, u, p) for n, (u, p) in PROBES.items()])
    out = {}
    for r in results:
        out[r["name"]] = {"status": r["status"], "models": r["models"]}
    return out


@app.get("/api/llm/discover")
async def llm_discover():
    """Legacy alias of /api/llm/providers (superset) for fleet-standard clients."""
    return await llm_providers()


_CURATED_MODELS = {
    "ollama": [{"name": "llama3.2:3b"}, {"name": "qwen2.5:7b"}, {"name": "mistral:7b"}],
    "lm-studio": [{"name": "local-model"}],
    "vllm": [{"name": "local-model"}],
}


@app.get("/api/llm/models")
async def llm_models():
    """Model list per provider: live when reachable, curated fallback otherwise."""
    providers = await llm_providers()
    out: dict = {}
    for name, info in providers.items():
        models = info.get("models") or []
        if not models:
            models = _CURATED_MODELS.get(name, [])
        out[name] = {"status": info.get("status"), "models": models}
    return out


@app.get("/api/llm/onboarding")
async def llm_onboarding():
    """Fresh-install starter facts + recommended path for the under-hero cue."""
    providers = await llm_providers()
    detected = [n for n, i in providers.items() if i.get("status") == "detected"]
    if detected:
        path = f"Use {detected[0]} ({providers[detected[0]]['models'][0]['name'] if providers[detected[0]]['models'] else 'default model'}) — already running locally, free."
    else:
        path = "Install Ollama (https://ollama.com) and run `ollama pull llama3.2:3b` — free, local, no key needed."
    return {
        "facts": [
            "Chat and AI tools call the backend proxy POST /api/llm/chat — keys never leave the server.",
            "Ollama :11434, LM Studio :1234, vLLM :8000 are auto-detected on mount.",
            "Dashboard shows MOCK data until MuJoCo is installed (`uv sync` + MSVC fix).",
        ],
        "recommended_path": path,
        "providers_detected": detected,
    }


@app.post("/api/shutdown")
async def api_shutdown():
    """Orderly exit for the fleet launcher: 200 now, process exit ~500ms later."""
    import asyncio

    async def _exit_later():
        await asyncio.sleep(0.5)
        activity_log.info("server", "Shutdown via POST /api/shutdown")
        os._exit(0)

    asyncio.create_task(_exit_later())
    return {"success": True, "message": "Shutting down in ~500ms."}


@app.post("/api/chat/stream")
@app.post("/api/llm/chat/stream")
async def llm_chat_stream(body: dict):
    """Streaming chat proxy (SSE, OpenAI-style chunks) — the preferred Chat path."""
    import httpx
    from fastapi.responses import StreamingResponse

    provider = body.get("provider", "ollama")
    model = body.get("model", "llama3.2:3b")
    prompt = body.get("prompt", "")
    system = body.get("system", "")

    async def _ollama_stream():
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                async with client.stream(
                    "POST",
                    "http://127.0.0.1:11434/api/generate",
                    json={
                        "model": model,
                        "prompt": f"{system}\n\n{prompt}" if system else prompt,
                        "stream": True,
                    },
                ) as resp:
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                            text = chunk.get("response", "")
                        except (ValueError, AttributeError):
                            continue
                        if text:
                            yield f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n"
                        if chunk.get("done"):
                            break
        except httpx.HTTPError as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        yield "data: [DONE]\n\n"

    async def _once_stream():
        result = await llm_chat(body)
        if "error" in result:
            yield f"data: {json.dumps({'error': result['error']})}\n\n"
        else:
            text = result.get("response", "")
            yield f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n"
        yield "data: [DONE]\n\n"

    gen = _ollama_stream() if provider == "ollama" else _once_stream()
    return StreamingResponse(gen, media_type="text/event-stream")


@app.post("/api/llm/chat")
async def llm_chat(body: dict):
    import httpx

    provider = body.get("provider", "ollama")
    model = body.get("model", "llama3.2:3b")
    prompt = body.get("prompt", "")
    system = body.get("system", "")

    if provider == "ollama":
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                resp = await client.post(
                    "http://127.0.0.1:11434/api/generate",
                    json={
                        "model": model,
                        "prompt": f"{system}\n\n{prompt}" if system else prompt,
                        "stream": False,
                    },
                )
                return resp.json()
        except (httpx.HTTPError, ValueError) as e:
            return {"error": str(e)}

    base = {"lm-studio": "http://127.0.0.1:1234", "vllm": "http://127.0.0.1:8000"}.get(provider)
    if not base:
        return {"error": f"Unknown provider: {provider}"}
    try:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{base}/v1/chat/completions",
                json={"model": model, "messages": messages, "stream": False},
            )
            data = resp.json()
        return {"response": data["choices"][0]["message"]["content"]}
    except (httpx.HTTPError, KeyError, IndexError, TypeError) as e:
        return {"error": str(e)}


@app.api_route("/mcp", methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def mcp_without_slash():
    """Clients configured with ".../mcp" reach the mount at ".../mcp/" (307 keeps the method)."""
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/mcp/", status_code=307)


# Mount MCP HTTP (single shared instance — lifespan is wired above)
app.mount("/mcp", _mcp_app)


def mount_frontend(target: FastAPI, dist_dir: Path) -> None:
    """Serve the built webapp, answering client-side routes (/viewer, ...) with the app shell.

    A path that names a file is served as that file. Anything else that does not look like a
    file or an API call gets index.html, so reloads and pasted deep links work.
    """
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    root = dist_dir.resolve()

    @target.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str):
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root in candidate.parents:
            return FileResponse(candidate)
        first = path.split("/", 1)[0]
        if first in ("api", "mcp", "ws", "assets", "health") or "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(root / "index.html")


# Serve frontend static files (if dist exists)
dist = Path(__file__).resolve().parent.parent / "dist"
if dist.is_dir():
    mount_frontend(app, dist)


def run_dev() -> None:
    import uvicorn

    port = int(os.environ.get("MUJOCO_MCP_PORT", "11046"))
    uvicorn.run(
        "web_sota.backend.server:app",
        host="127.0.0.1",
        port=port,
        log_level="info",
        reload=True,
    )


if __name__ == "__main__":
    if "--port" in sys.argv:
        idx = sys.argv.index("--port")
        if idx + 1 < len(sys.argv):
            os.environ["MUJOCO_MCP_PORT"] = sys.argv[idx + 1]
    run_dev()
