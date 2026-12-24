"""Which HTTP requests this backend really received, for the installer smoke test.

A page can show its title although its requests never arrive. The smoke test therefore asks
the backend itself (mcp-central-docs, standards/VERIFICATION.md section 4).
"""

import time
from collections import deque

REQUEST_LOG_PATH = "/api/v1/request-log"


class RequestLog:
    """ASGI middleware. It only watches, so streamed responses pass through unchanged."""

    # Shared by the app's middleware instance and the route that reads it.
    entries: deque[dict] = deque(maxlen=200)
    count = 0  # all requests since the start, not only the ones still in `entries`

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == REQUEST_LOG_PATH:
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        entry = {
            "method": scope["method"],
            "path": scope["path"],
            "origin": headers.get(b"origin", b"").decode("latin-1"),
            "client": scope["client"][0] if scope.get("client") else "",
            "timestamp": time.time(),
            "status": None,
        }
        RequestLog.entries.append(entry)
        RequestLog.count += 1

        async def send_and_note_status(message):
            if message["type"] == "http.response.start":
                entry["status"] = message["status"]
            await send(message)

        await self.app(scope, receive, send_and_note_status)
