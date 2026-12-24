"""Tests for mujoco-mcp FastAPI backend routes."""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest
from fastapi.testclient import TestClient

from web_sota.backend.server import app

client = TestClient(app)


class TestHealth:
    def test_health_returns_200(self):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert "mujoco_available" in data

    def test_api_health_match(self):
        resp = client.get("/api/health")
        assert resp.status_code == 200


class TestAI:
    def test_workflow_empty_goal_422(self):
        resp = client.post("/api/ai/workflow", json={})
        assert resp.status_code == 422

    def test_discover_model(self):
        resp = client.post("/api/ai/discover-model", json={"description": "test"})
        assert resp.status_code == 200

    def test_nl_control(self):
        resp = client.post("/api/ai/nl-control", json={"prompt": "test", "job_id": "none"})
        assert resp.status_code == 200

    def test_analyze_state(self):
        resp = client.post("/api/ai/analyze-state", json={"job_id": "none"})
        assert resp.status_code == 200

    def test_analyze_logs(self):
        resp = client.post("/api/ai/analyze-logs", json={"job_id": "none"})
        assert resp.status_code == 200


class TestLLM:
    def test_providers(self):
        resp = client.get("/api/llm/providers")
        assert resp.status_code == 200
        data = resp.json()
        assert "ollama" in data


class TestSettings:
    def test_settings(self):
        resp = client.get("/api/settings")
        assert resp.status_code in (
            200,
            404,
        )  # settings endpoint may not exist in basic setup


class TestSimulationAssets:
    """The 3D viewer needs meshes, height fields and textures; too large for the websocket."""

    def test_assets_of_a_job_are_served(self, tmp_path, monkeypatch):
        import web_sota.backend.server as backend

        monkeypatch.setattr(backend, "_JOBS_DIR", tmp_path)
        (tmp_path / "abc123").mkdir()
        (tmp_path / "abc123" / "assets.bin").write_bytes(b"MJA1" + bytes(2000))

        resp = client.get("/api/simulations/abc123/assets", headers={"accept-encoding": "gzip"})

        assert resp.status_code == 200
        assert resp.content == b"MJA1" + bytes(2000)
        assert resp.headers["content-type"] == "application/octet-stream"
        assert resp.headers.get("content-encoding") == "gzip"

    def test_job_without_assets_is_404(self, tmp_path, monkeypatch):
        import web_sota.backend.server as backend

        monkeypatch.setattr(backend, "_JOBS_DIR", tmp_path)

        assert client.get("/api/simulations/nope/assets").status_code == 404

    def test_job_id_cannot_leave_the_jobs_folder(self, tmp_path, monkeypatch):
        import web_sota.backend.server as backend

        monkeypatch.setattr(backend, "_JOBS_DIR", tmp_path / "jobs")
        (tmp_path / "jobs").mkdir()
        (tmp_path / "assets.bin").write_bytes(b"MJA1")

        assert client.get("/api/simulations/..%2F/assets").status_code == 404
        assert client.get("/api/simulations/../assets").status_code in (404, 405)


class TestSimStream:
    """The viewer socket must push state as it changes.

    Before 2026-12-20 each loop first waited up to 5 s for a client message, so a "live" view
    refreshed once every five seconds.
    """

    def _job(self, tmp_path, monkeypatch):
        import web_sota.backend.routes.sim_ws as sim_ws

        monkeypatch.setattr(sim_ws, "_JOBS_DIR", tmp_path)
        job = tmp_path / "abc123"
        job.mkdir()
        (job / "metadata.json").write_text('{"body_names": ["world"]}')
        (job / "state.json").write_text('{"time": 0.0, "step": 0}')
        return job

    def test_state_arrives_promptly_and_keeps_arriving(self, tmp_path, monkeypatch):
        import os
        import time

        job = self._job(tmp_path, monkeypatch)
        with client.websocket_connect("/ws/sim/abc123") as ws:
            assert ws.receive_json()["type"] == "meta"
            started = time.monotonic()
            assert ws.receive_json()["data"]["step"] == 0
            (job / "state.json").write_text('{"time": 0.1, "step": 50}')
            os.utime(job / "state.json", (time.time() + 1, time.time() + 1))
            assert ws.receive_json()["data"]["step"] == 50
            assert time.monotonic() - started < 1.0

    def test_ping_is_answered_while_streaming(self, tmp_path, monkeypatch):
        self._job(tmp_path, monkeypatch)
        with client.websocket_connect("/ws/sim/abc123") as ws:
            ws.receive_json()
            ws.send_text("ping")
            kinds = [ws.receive_json()["type"] for _ in range(2)]
            assert "pong" in kinds

    def test_stream_ends_with_done_when_the_job_completes(self, tmp_path, monkeypatch):
        job = self._job(tmp_path, monkeypatch)
        (job / "completed.txt").write_text("completed at step 0")
        with client.websocket_connect("/ws/sim/abc123") as ws:
            kinds = [ws.receive_json()["type"] for _ in range(3)]
            assert kinds == ["meta", "state", "done"]

    @pytest.mark.parametrize("refused_call", ["read_text", "stat"])
    def test_last_state_is_sent_when_windows_refuses_the_file_for_a_moment(
        self, tmp_path, monkeypatch, refused_call
    ):
        """The runner replaces state.json by rename; an open at that instant is refused."""
        job = self._job(tmp_path, monkeypatch)
        (job / "completed.txt").write_text("completed at step 0")
        refused = [0]
        original = getattr(Path, refused_call)

        def busy(self, *args, **kwargs):
            if self.name == "state.json" and refused[0] < 2:
                refused[0] += 1
                raise PermissionError(13, "Permission denied", str(self))
            return original(self, *args, **kwargs)

        # Driven directly: with the test client, a stream that dies early hangs the test.
        import web_sota.backend.routes.sim_ws as sim_ws

        sent = []

        class Socket:
            async def accept(self):
                pass

            async def send_json(self, message):
                sent.append(message["type"])

            async def receive_text(self):
                await asyncio.Event().wait()

        monkeypatch.setattr(Path, refused_call, busy)
        asyncio.run(asyncio.wait_for(sim_ws.sim_state_stream(Socket(), "abc123"), timeout=5))
        assert sent == ["meta", "state", "done"]


class TestSpaFallback:
    """Client-side routes must survive a reload or a pasted link (they returned 404)."""

    def _app(self, tmp_path):
        from fastapi import FastAPI

        from web_sota.backend.server import mount_frontend

        (tmp_path / "assets").mkdir()
        (tmp_path / "index.html").write_text("<html>app shell</html>")
        (tmp_path / "assets" / "app.js").write_text("console.log(1)")
        spa = FastAPI()
        mount_frontend(spa, tmp_path)
        return TestClient(spa)

    def test_deep_link_serves_the_app_shell(self, tmp_path):
        resp = self._app(tmp_path).get("/viewer")
        assert resp.status_code == 200 and "app shell" in resp.text

    def test_real_files_are_still_served(self, tmp_path):
        assert self._app(tmp_path).get("/assets/app.js").text == "console.log(1)"

    def test_missing_asset_and_unknown_api_path_stay_404(self, tmp_path):
        spa = self._app(tmp_path)
        assert spa.get("/assets/missing.js").status_code == 404
        assert spa.get("/api/nope").status_code == 404
        assert spa.get("/favicon.ico").status_code == 404


class TestMcpEndpoint:
    """MCP clients are usually configured with ".../mcp"; only ".../mcp/" was answered (405)."""

    def test_mcp_without_trailing_slash_redirects_keeping_the_method(self):
        resp = client.post("/mcp", json={}, follow_redirects=False)

        assert resp.status_code == 307
        assert resp.headers["location"].endswith("/mcp/")


def test_request_log_counts_what_arrived():
    """The installer smoke test compares two counts, so asking must not add to them."""
    before = client.get("/api/v1/request-log").json()["count"]
    client.get("/api/health", headers={"origin": "http://tauri.localhost"})
    client.get("/api/no-such-route")
    after = client.get("/api/v1/request-log").json()
    assert after["count"] == before + 2
    health, missing = after["requests"][-2:]
    assert (health["path"], health["origin"]) == ("/api/health", "http://tauri.localhost")
    assert (health["status"], missing["status"]) == (200, 404)


def test_every_part_of_a_release_has_the_same_version():
    repo = Path(__file__).resolve().parent.parent
    version = client.get("/api/health").json()["version"]
    for name in ("native/tauri.conf.json", "mcpb/manifest.json", "manifest.json", "glama.json"):
        assert json.loads((repo / name).read_text(encoding="utf-8"))["version"] == version, name
    for name in ("pyproject.toml", "mcpb/pyproject.toml"):
        assert f'\nversion = "{version}"\n' in (repo / name).read_text(encoding="utf-8"), name
