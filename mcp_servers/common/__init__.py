"""Shared bits for every ReviewMate MCP server."""

import contextlib
import hmac
import logging
import os
import time
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.types import ASGIApp, Receive, Scope, Send

USER_AGENT = "ReviewMateAI/0.1 (portfolio demo)"


def make_server(name: str, default_port: int, instructions: str) -> FastMCP:
    """FastMCP over streamable HTTP, stateless.

    * stateless_http: every request stands alone (no server-side session), so the
      service can restart, sleep on a free tier, or scale to N instances safely.
    * json_response: plain JSON replies instead of an SSE stream; our tools return
      one result each, so streaming buys nothing.
    * streamable_http_path="/mcp": the endpoint inside whatever path we mount it at.
    """
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(levelname)s %(name)s: %(message)s")
    return FastMCP(
        name,
        instructions=instructions,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", default_port)),
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        transport_security=_transport_security(),
    )


def _transport_security() -> TransportSecuritySettings:
    """DNS-rebinding protection: a malicious web page tricks a browser into calling a
    server on localhost. Two modes:
    * no MCP_AUTH_TOKEN (local dev): only accept Host: localhost / 127.0.0.1.
    * token set (deployed): the bearer token already stops rebinding (the attacker's
      page can't know it), and Host is the platform's domain, so don't pin hosts.
    """
    if os.getenv("MCP_AUTH_TOKEN"):
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "127.0.0.1", "localhost"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    )


class BearerAuth:
    """Require `Authorization: Bearer <MCP_AUTH_TOKEN>` on MCP routes.

    On Render's free tier the MCP servers have to be public web services, so
    without this anyone could call them (and spend our GitHub API quota). /health
    stays open for uptime checks. With no token configured (local dev), auth is off.
    """

    def __init__(self, app: ASGIApp, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not scope["path"].endswith("/health"):
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(auth, b"Bearer " + self.token):  # constant-time compare
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app(servers: dict[str, FastMCP]) -> ASGIApp:
    """One ASGI app serving one or more MCP servers.

    {"": weather}                       -> /mcp
    {"weather": w, "flights": f, ...}   -> /weather/mcp, /flights/mcp, ...
    Each FastMCP's session manager must be running, so we start them all in the lifespan.
    """

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for mcp in servers.values():
                await stack.enter_async_context(mcp.session_manager.run())
            yield

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "servers": sorted(m.name for m in servers.values())})

    routes: list = [Route("/health", health)]
    for prefix, mcp in servers.items():
        app = mcp.streamable_http_app()
        routes.append(Mount(f"/{prefix}" if prefix else "/", app=app))
    app: ASGIApp = Starlette(routes=routes, lifespan=lifespan)
    if token := os.getenv("MCP_AUTH_TOKEN"):
        app = BearerAuth(app, token)
    return app


def serve(servers: dict[str, FastMCP], default_port: int) -> None:
    import uvicorn

    uvicorn.run(build_app(servers), host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", default_port)),
                log_level=os.getenv("LOG_LEVEL", "info").lower())


class TTLCache:
    """Tiny in-memory cache. GitHub rate-limits API calls,
    and the eval suite repeats the same requests, so caching matters."""

    def __init__(self, ttl_s: float, max_items: int = 512):
        self.ttl, self.max = ttl_s, max_items
        self._d: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any) -> Any | None:
        hit = self._d.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        self._d.pop(key, None)
        return None

    def set(self, key: Any, value: Any) -> None:
        if len(self._d) >= self.max:
            self._d.pop(next(iter(self._d)))
        self._d[key] = (time.monotonic() + self.ttl, value)
