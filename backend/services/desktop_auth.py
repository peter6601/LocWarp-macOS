"""Desktop-only auth: protects all non-phone API endpoints from LAN
attackers when the FastAPI server is bound to 0.0.0.0 (required for the
phone-control feature to be reachable from the user's phone on the same
WiFi).

Auth model:
  * On startup we generate a 64-hex token and persist it to
    ~/.locwarp/desktop_token (chmod 0600 on POSIX). The desktop UI
    (Electron) reads the file and attaches the token via the
    `X-LocWarp-Desktop-Token` header on every HTTP request, or via the
    `?t=` query param on the WebSocket handshake.
  * Phone-control routes (/phone, /api/phone/*) are exempt because they
    have their own 6-digit PIN gate handled inside phone_control.py.
  * Localhost requests (127.0.0.1, ::1) are also accepted without a
    token — this keeps `curl http://127.0.0.1:8777/...` and the API
    docs page usable for local debugging while still blocking LAN
    attackers (whose source IP will be the LAN address, never loopback).

Security notes:
  * `secrets.compare_digest` for constant-time comparison.
  * Token is regenerated only if the file is missing/corrupt; preserving
    the same token across restarts means the desktop UI doesn't have to
    re-read it on every backend bounce.
"""

from __future__ import annotations

import logging
import os
import secrets
import stat
from pathlib import Path

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("locwarp.auth")

TOKEN_FILE = Path.home() / ".locwarp" / "desktop_token"

# Public paths that bypass auth even from non-loopback origins.
# Phone routes have their own PIN; metadata/docs are read-only and harmless.
_PUBLIC_PATHS = {
    "/",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
}
_PUBLIC_PREFIXES = (
    "/phone",        # phone HTML page (gated by PIN at form submit)
    "/api/phone",    # phone auth + actions (own PIN gate)
    "/static",
)

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _load_or_create_token() -> str:
    if TOKEN_FILE.exists():
        try:
            t = TOKEN_FILE.read_text(encoding="utf-8").strip()
            if len(t) >= 32 and all(c in "0123456789abcdef" for c in t.lower()):
                return t
        except OSError as e:
            logger.warning("Existing desktop token unreadable, regenerating: %s", e)

    t = secrets.token_hex(32)  # 64 hex chars
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(t, encoding="utf-8")
        try:
            os.chmod(TOKEN_FILE, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass  # best-effort on Windows
    except OSError as e:
        logger.error("Could not persist desktop token to %s: %s", TOKEN_FILE, e)
    return t


_DESKTOP_TOKEN = _load_or_create_token()


def get_desktop_token() -> str:
    return _DESKTOP_TOKEN


def _is_public_path(path: str) -> bool:
    if path in _PUBLIC_PATHS:
        return True
    return any(path.startswith(p) for p in _PUBLIC_PREFIXES)


def _is_loopback(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    return host in _LOOPBACK_HOSTS


def check_token(provided: str | None) -> bool:
    if not provided:
        return False
    return secrets.compare_digest(provided, _DESKTOP_TOKEN)


class DesktopAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # WebSocket handshake — the route itself enforces token via query param.
        if path.startswith("/ws"):
            return await call_next(request)

        if _is_public_path(path):
            return await call_next(request)

        if request.method == "OPTIONS":
            return await call_next(request)

        if _is_loopback(request):
            return await call_next(request)

        token = (
            request.headers.get("X-LocWarp-Desktop-Token")
            or request.query_params.get("t")
        )
        if not check_token(token):
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={
                    "detail": {
                        "code": "desktop_auth_required",
                        "message": "Missing or invalid desktop token",
                    }
                },
            )

        return await call_next(request)
