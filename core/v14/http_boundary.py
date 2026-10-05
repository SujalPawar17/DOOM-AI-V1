"""V14.1 HTTP / WebSocket security boundary shared by the dashboard and the IDE app.

Default-deny for every ``/api/*`` and ``/ws/*`` path that is not explicitly public or
handled by its own boundary (the V6.2.6 ASK plane keeps its existing checks):

1. Origin   — browser Origin must be in the explicit allowlist; WebSockets must send an
              allowed Origin (CORS does not apply to WebSockets); state-changing requests
              without Origin must be same-origin per Sec-Fetch-Site.
2. Session  — a valid, unexpired, unrevoked ASK session (owner-scoped, HttpOnly,
              SameSite=Strict cookie) is required.
3. CSRF     — state-changing HTTP methods must echo the session's CSRF token.

The authenticated session row is placed in ``scope["state"]["doom_session"]`` so handlers
derive identity from it — never from request fields. Every denial (and every allowed
state-changing request) is recorded by ``core.v14.security_audit`` without secret values.
"""

from __future__ import annotations

import hmac
import logging
import os
from http.cookies import SimpleCookie
from typing import Any, Callable, Collection, Dict, Iterable, Optional, Tuple

from core.v14 import security_audit

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "x-doom-csrf"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOG = logging.getLogger("doom.security")


def safe_origins(origins: Iterable[str]) -> frozenset:
    """Explicit http(s) origins only: wildcards, 'null' and malformed entries are dropped,
    so a credentialed CORS policy can never become a wildcard."""
    out = set()
    for raw in origins or ():
        origin = str(raw or "").strip().rstrip("/")
        if origin in ("", "*", "null") or "*" in origin:
            continue
        if origin.startswith(("http://", "https://")):
            out.add(origin)
    return frozenset(out)


def bind_host(env_var: str, default: str = "127.0.0.1") -> str:
    """Loopback unless the owner explicitly opts into network exposure."""
    host = (os.getenv(env_var) or "").strip() or default
    if host not in LOOPBACK_HOSTS and os.getenv("DOOM_ALLOW_NETWORK_BIND", "").strip() != "1":
        _LOG.warning("%s=%s ignored: non-loopback bind requires DOOM_ALLOW_NETWORK_BIND=1", env_var, host)
        return default
    return host


def _headers(scope: Dict[str, Any]) -> Dict[str, str]:
    return {k.decode("latin1").lower(): v.decode("latin1") for k, v in (scope.get("headers") or [])}


def _cookie(headers: Dict[str, str], name: str) -> str:
    jar = SimpleCookie()
    try:
        jar.load(headers.get("cookie", ""))
    except Exception:
        return ""
    morsel = jar.get(name)
    return morsel.value if morsel else ""


def csrf_matches(provided: str, session: Dict[str, Any]) -> bool:
    expected = str(session.get("csrf_token") or "").encode("utf-8")
    given = str(provided or "").encode("utf-8")
    return bool(expected) and len(given) == len(expected) and hmac.compare_digest(given, expected)


class SecurityBoundaryMiddleware:

    def __init__(self, app: Any, *, surface: str, origins: Callable[[], Iterable[str]],
                 session_loader: Callable[[str], Optional[Dict[str, Any]]], cookie_name: str,
                 public: Collection[Tuple[str, str]] = (), skip_prefixes: Tuple[str, ...] = (),
                 protected_prefixes: Tuple[str, ...] = ("/api/", "/ws/")):
        self.app = app
        self.surface = surface
        self.origins = origins
        self.session_loader = session_loader
        self.cookie_name = cookie_name
        self.public = frozenset(public)
        self.skip_prefixes = tuple(skip_prefixes)
        self.protected_prefixes = tuple(protected_prefixes)

    def _skipped(self, path: str) -> bool:
        if not path.startswith(self.protected_prefixes):
            return True
        return any(path == p or path.startswith(p + "/") for p in self.skip_prefixes)

    async def __call__(self, scope, receive, send):
        kind = scope.get("type")
        path = scope.get("path") or ""
        if kind not in ("http", "websocket") or self._skipped(path):
            return await self.app(scope, receive, send)
        method = (scope.get("method") or "GET").upper() if kind == "http" else "WEBSOCKET"
        if method == "OPTIONS":  # CORS preflight: carries no credentials, CORSMiddleware decides
            return await self.app(scope, receive, send)
        headers = _headers(scope)
        allowed = safe_origins(self.origins())
        origin = (headers.get("origin") or "").strip().rstrip("/")
        if kind == "websocket":
            origin_ok = bool(origin) and origin in allowed
        elif origin:
            origin_ok = origin in allowed
        elif method in SAFE_METHODS:
            origin_ok = True
        else:
            origin_ok = (headers.get("sec-fetch-site") or "").strip().lower() in ("same-origin", "none")
        if not origin_ok:
            return await self._deny(scope, receive, send, kind, method, path, 403, "ORIGIN")
        if (method, path) in self.public:
            return await self.app(scope, receive, send)
        raw = _cookie(headers, self.cookie_name)
        session = self.session_loader(raw) if raw else None
        if not session:
            return await self._deny(scope, receive, send, kind, method, path, 401, "UNAUTHENTICATED")
        if kind == "http" and method not in SAFE_METHODS:
            if not csrf_matches(headers.get(CSRF_HEADER, ""), session):
                return await self._deny(scope, receive, send, kind, method, path, 403, "CSRF")
            security_audit.record(f"{self.surface}_HTTP", "ALLOW", "AUTHENTICATED", method=method, path=path,
                                  owner=session.get("owner_id"))
        scope.setdefault("state", {})["doom_session"] = session
        return await self.app(scope, receive, send)

    async def _deny(self, scope, receive, send, kind, method, path, status, reason):
        security_audit.record(f"{self.surface}_{'WS' if kind == 'websocket' else 'HTTP'}", "DENY", reason,
                              method=method, path=path)
        if kind == "websocket":
            await receive()  # websocket.connect
            await send({"type": "websocket.close", "code": 4000 + status})
            return
        from starlette.responses import JSONResponse
        body = {"ok": False, "error": {401: "unauthenticated", 403: reason.lower()}.get(status, "forbidden")}
        await JSONResponse(body, status_code=status)(scope, receive, send)


def session_of(request: Any) -> Dict[str, Any]:
    """The authenticated session row placed by the boundary (empty dict if absent)."""
    try:
        return dict(request.state.doom_session or {})
    except AttributeError:
        return {}
