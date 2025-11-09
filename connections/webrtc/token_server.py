"""
Minimal LiveKit token server (no external web framework).

Provides GET /token?room=<room>&user=<identity>
Returns JSON: { token: <jwt> }

Reads LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET from .env/ENV.
Listens on 127.0.0.1:8787 by default.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
from datetime import timedelta
from typing import Tuple

from dotenv import load_dotenv
from livekit.api import AccessToken, VideoGrants  # type: ignore


load_dotenv()

HOST = os.getenv("TOKEN_SERVER_HOST", "127.0.0.1")
PORT = int(os.getenv("TOKEN_SERVER_PORT", "8787"))


def _cors_headers() -> list[Tuple[str, str]]:
    return [
        ("Access-Control-Allow-Origin", "*"),
        ("Access-Control-Allow-Methods", "GET, OPTIONS"),
        ("Access-Control-Allow-Headers", "Content-Type, Authorization"),
    ]


def _make_token(room: str, identity: str) -> str:
    api_key = os.getenv("LIVEKIT_API_KEY")
    api_secret = os.getenv("LIVEKIT_API_SECRET")
    if not api_key or not api_secret:
        raise RuntimeError("LIVEKIT_API_KEY/SECRET not set")

    grants = VideoGrants(
        room_join=True,
        can_publish=True,
        can_subscribe=True,
        can_publish_data=True,
        room=room,
    )

    token = (
        AccessToken(api_key=api_key, api_secret=api_secret)
        .with_grants(grants)
        .with_identity(identity)
        .with_ttl(timedelta(hours=1))
    )
    return token.to_jwt()


class TokenHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        for k, v in _cors_headers():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        for k, v in _cors_headers():
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):  # noqa: N802
        try:
            parsed = urlparse(self.path)
            if parsed.path != "/token":
                self._send_json(404, {"error": "not found"})
                return

            params = parse_qs(parsed.query or "")
            room = (params.get("room") or [""])[0].strip()
            user = (params.get("user") or [""])[0].strip()
            if not room:
                self._send_json(400, {"error": "missing room"})
                return
            if not user:
                user = f"web-{os.getpid()}"

            token = _make_token(room, user)
            self._send_json(200, {"token": token})
        except Exception as e:  # pragma: no cover
            self._send_json(500, {"error": str(e)})


def main():  # pragma: no cover
    server = HTTPServer((HOST, PORT), TokenHandler)
    print(f"[token] LiveKit token server listening on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":  # pragma: no cover
    main()

