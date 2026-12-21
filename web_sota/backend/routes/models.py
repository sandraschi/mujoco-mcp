"""Model depot routes — list, load, and seed from Menagerie."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

import httpx
from fastapi import APIRouter

from mujoco_mcp import scene_compose
from mujoco_mcp.server import _load_depot, _register_model

router = APIRouter(tags=["Models"])


MENAGERIE = {
    "cartpole": "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets/inverted_pendulum.xml",
    "hopper": "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets/hopper.xml",
    "walker": "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets/walker2d.xml",
    "ant": "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets/ant.xml",
    "humanoid": "https://raw.githubusercontent.com/Farama-Foundation/Gymnasium/main/gymnasium/envs/mujoco/assets/humanoid.xml",
    "unitree_h1": "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main/unitree_h1/scene.xml",
    "unitree_go2": "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main/unitree_go2/scene.xml",
}


@router.get("/api/models")
async def list_models():
    depot = _load_depot()
    return {"models": depot, "count": len(depot)}


# Working out a footprint means compiling the model, so each is kept until its file changes.
_FOOTPRINTS: dict[tuple[str, float], dict | None] = {}


def _footprint(path: str) -> dict | None:
    try:
        key = (path, Path(path).stat().st_mtime)
    except OSError:
        return None
    if key not in _FOOTPRINTS:
        _FOOTPRINTS[key] = scene_compose.footprint(Path(path))
    return _FOOTPRINTS[key]


@router.get("/api/models/footprints")
async def model_footprints():
    """Each depot model seen from above: its outline and height, or null if it has none."""
    depot = _load_depot()

    def work() -> dict:
        return {name: _footprint(entry.get("path", "")) for name, entry in depot.items()}

    return {"footprints": await asyncio.to_thread(work)}


@router.post("/api/models/load")
async def load_model(body: dict):
    name = body.get("name", "")
    uri = body.get("uri", "")
    if not name or not uri:
        return {"success": False, "error": "Both name and uri are required"}
    return await asyncio.to_thread(_register_model, uri, name)


@router.post("/api/models/seed")
async def seed_models():
    """Fetch the starter models. Each is compiled; one that fails is reported, not registered."""
    depot = _load_depot()
    ok, failed = [], []
    for name, url in MENAGERIE.items():
        if name in depot:
            ok.append(name)
            continue
        result = await asyncio.to_thread(_register_model, url, name)
        if result.get("success"):
            ok.append(name)
        else:
            failed.append({"name": name, "error": result.get("error", "unknown error")})
    return {"success": not failed, "seeded": ok, "failed": failed, "count": len(ok)}


_MENAGERIE_REPO = "google-deepmind/mujoco_menagerie"
_MENAGERIE_RAW = "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/main"
_MENAGERIE_CACHE: list[dict] | None = None


@router.get("/api/menagerie")
async def list_menagerie(search: str = ""):
    """List available models from the MuJoCo Menagerie GitHub repo."""
    global _MENAGERIE_CACHE
    if _MENAGERIE_CACHE is None:
        url = f"https://api.github.com/repos/{_MENAGERIE_REPO}/contents/"
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            items = resp.json()
        _MENAGERIE_CACHE = [
            {
                "name": item["name"],
                "type": item["type"],
                "url": f"{_MENAGERIE_RAW}/{item['name']}/scene.xml",
            }
            for item in items
            if item["type"] == "dir"
        ]
    results = _MENAGERIE_CACHE
    if search:
        results = [m for m in results if search.lower() in m["name"].lower()]
    return {"models": results, "count": len(results), "total": len(_MENAGERIE_CACHE)}


@router.post("/api/menagerie/load")
async def load_from_menagerie(body: dict):
    """Download a model from the MuJoCo Menagerie by name, with its includes and meshes."""
    name = body.get("name", "")
    if not name:
        return {"success": False, "error": "name is required"}
    return await asyncio.to_thread(_register_model, f"{_MENAGERIE_RAW}/{name}/scene.xml", name)
