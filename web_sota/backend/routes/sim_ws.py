"""WebSocket endpoint for streaming sim state to the 3D viewer."""

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

_REPO_ROOT = Path(__file__).resolve().parents[3]
_JOBS_DIR = _REPO_ROOT / "jobs"

router = APIRouter()


@router.websocket("/ws/sim/{job_id}")
async def sim_state_stream(ws: WebSocket, job_id: str):
    await ws.accept()
    job_dir = _JOBS_DIR / job_id
    if not job_dir.is_dir():
        await ws.send_json({"error": f"Job {job_id} not found"})
        await ws.close()
        return

    state_path = job_dir / "state.json"
    meta_path = job_dir / "metadata.json"
    meta = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())

    await ws.send_json({"type": "meta", "data": meta})

    async def answer_pings():
        # Runs beside the state loop. Waiting for client messages inside that loop held every
        # state update back by up to 5 s.
        try:
            while True:
                if await ws.receive_text() == "ping":
                    await ws.send_json({"type": "pong"})
        except (WebSocketDisconnect, RuntimeError):
            pass

    pings = asyncio.create_task(answer_pings())
    last_mtime = 0
    try:
        while not pings.done():
            if state_path.exists():
                mtime = state_path.stat().st_mtime
                if mtime != last_mtime:
                    last_mtime = mtime
                    try:
                        state = json.loads(state_path.read_text())
                    except (json.JSONDecodeError, OSError):
                        state = None  # a job from an older runner, caught mid-write
                    if state is not None:
                        await ws.send_json({"type": "state", "data": state})

            crashed = (job_dir / "error.txt").exists()
            if crashed or (job_dir / "completed.txt").exists():
                error = (job_dir / "error.txt").read_text() if crashed else None
                await ws.send_json({"type": "done", "error": error})
                break

            await asyncio.sleep(1 / 30)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        import logging

        logging.getLogger(__name__).exception("WebSocket error for job %s", job_id)
    finally:
        pings.cancel()
