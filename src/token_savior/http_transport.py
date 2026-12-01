"""Opt-in MCP Streamable HTTP transport for a shared token-savior server.

One process serves many clients. Each MCP session keeps its own default project
(see ``SlotManager.active_root``), so ``switch_project`` in one session never
redirects another. Binds 127.0.0.1 by default; set ``TOKEN_SAVIOR_HTTP_TOKEN``
to require ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import hmac
import sys
from contextlib import asynccontextmanager
from typing import Any

MCP_PATH = "/mcp"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class _McpEndpoint:
    """Raw ASGI endpoint: optional bearer check, then the SDK session manager."""

    def __init__(self, manager: Any, token: str | None):
        self._manager = manager
        self._token = token

    async def __call__(self, scope, receive, send):
        if self._token is not None:
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            given = headers.get(b"authorization", b"").decode("latin-1")
            expected = f"Bearer {self._token}"
            if not hmac.compare_digest(given.encode(), expected.encode()):
                body = b'{"error":"unauthorized"}'
                await send({"type": "http.response.start", "status": 401, "headers": [
                    (b"content-type", b"application/json"),
                    (b"www-authenticate", b"Bearer"),
                    (b"content-length", str(len(body)).encode()),
                ]})
                await send({"type": "http.response.body", "body": body})
                return
        await self._manager.handle_request(scope, receive, send)


def build_app(server: Any, token: str | None = None, host: str = "127.0.0.1"):
    """Starlette ASGI app exposing ``server`` over Streamable HTTP at /mcp."""
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from starlette.applications import Starlette
    from starlette.routing import Route

    kwargs: dict[str, Any] = {}
    if host in _LOOPBACK:
        try:
            from mcp.server.transport_security import TransportSecuritySettings

            kwargs["security_settings"] = TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
                allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
            )
        except Exception:  # older SDK without transport security settings
            pass
    manager = StreamableHTTPSessionManager(app=server, **kwargs)

    @asynccontextmanager
    async def lifespan(_app):
        async with manager.run():
            yield

    return Starlette(routes=[Route(MCP_PATH, endpoint=_McpEndpoint(manager, token))],
                     lifespan=lifespan)


async def serve_http(server: Any, host: str, port: int, token: str | None = None) -> None:
    import uvicorn

    if host not in _LOOPBACK and not token:
        print("[token-savior] WARNING: HTTP bound to a non-loopback address without "
              "TOKEN_SAVIOR_HTTP_TOKEN; anyone who can reach it can read the indexed code.",
              file=sys.stderr)
    app = build_app(server, token, host)
    print(f"[token-savior] Streamable HTTP on http://{host}:{port}{MCP_PATH}"
          f"{' (bearer token required)' if token else ''}", file=sys.stderr)
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    await uvicorn.Server(config).serve()
