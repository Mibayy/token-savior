"""Shared server mode (issue #123): per-session / per-call project resolution
and the opt-in Streamable HTTP transport."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from contextlib import AsyncExitStack

import pytest

from token_savior import server as srv
from token_savior import server_state
from token_savior.slot_manager import (
    SlotManager,
    reset_session_id,
    set_session_id,
)


def _make_project(base, name, symbol):
    root = base / name
    root.mkdir()
    (root / ".git").mkdir()
    (root / "mod.py").write_text(f"def {symbol}():\n    return 1\n")
    return str(root)


@pytest.fixture
def two_projects(tmp_path, monkeypatch):
    a = _make_project(tmp_path, "alpha", "only_in_alpha")
    b = _make_project(tmp_path, "beta", "only_in_beta")
    mgr = SlotManager(server_state._CACHE_VERSION)
    mgr.register_roots([a, b])
    monkeypatch.setattr(server_state, "_slot_mgr", mgr)
    monkeypatch.setattr(server_state, "_racines_actives_vues", set())
    monkeypatch.setattr(server_state, "_STICKY_ACTIVE", False)
    return mgr, a, b


def _as_session(sid, fn, *a, **kw):
    tok = set_session_id(sid)
    try:
        return fn(*a, **kw)
    finally:
        reset_session_id(tok)


# -- stdio default unchanged -------------------------------------------------

def test_no_session_active_root_is_process_wide(two_projects):
    mgr, a, b = two_projects
    mgr.active_root = a
    assert mgr.active_root == a
    server_state.noter_racine_active(b)
    assert mgr.active_root == b            # historical behaviour
    srv._dispatch_tool("find_symbol", {"name": "only_in_alpha", "project": a}, "")
    assert mgr.active_root == a            # explicit hint auto-promotes (stdio)


def test_stdio_is_default_transport():
    ns = srv.parse_transport_args([], env={})
    assert (ns.transport, ns.host, ns.port) == ("stdio", "127.0.0.1", 8765)
    ns = srv.parse_transport_args(["--transport", "http", "--port", "9"], env={})
    assert (ns.transport, ns.port) == ("http", 9)
    ns = srv.parse_transport_args([], env={"TOKEN_SAVIOR_TRANSPORT": "http"})
    assert ns.transport == "http"
    assert srv._SESSION_SCOPED is False


# -- per-session default ------------------------------------------------------

def test_sessions_do_not_interfere(two_projects):
    mgr, a, b = two_projects
    mgr.active_root = a  # server default

    _as_session("s1", server_state.noter_racine_active, b)   # s1 switches to b
    assert _as_session("s1", lambda: mgr.active_root) == b
    assert _as_session("s2", lambda: mgr.active_root) == a   # falls back to default
    assert mgr.active_root == a                              # process default intact

    _as_session("s2", server_state.noter_racine_active, a)
    assert _as_session("s1", lambda: mgr.active_root) == b


def test_explicit_hint_is_per_call_and_moves_nothing(two_projects):
    mgr, a, b = two_projects
    mgr.active_root = a
    slot, err = _as_session("s1", mgr.resolve, "beta")
    assert not err and slot.root == b
    assert _as_session("s1", lambda: mgr.active_root) == a   # not promoted
    assert mgr.active_root == a
    # a path hint to a registered project does not promote either
    _as_session("s1", mgr.resolve, b)
    assert _as_session("s2", lambda: mgr.active_root) == a


def test_dispatch_precedence_and_isolation(two_projects):
    mgr, a, b = two_projects
    mgr.active_root = a

    def call(sid, **args):
        tok = set_session_id(sid)
        try:
            out = srv._dispatch_tool("find_symbol", {"name": args.pop("name"), **args}, "")
            return "\n".join(c.text for c in out)
        finally:
            reset_session_id(tok)

    sw = lambda sid, p: _as_session(
        sid, srv._dispatch_tool, "switch_project", {"name": p}, "")
    sw("s1", b)
    assert "mod.py" in call("s1", name="only_in_beta")           # session default
    assert "mod.py" in call("s2", name="only_in_alpha")           # server default
    assert "mod.py" in call("s2", name="only_in_beta", project=b)  # explicit wins
    assert "mod.py" in call("s1", name="only_in_alpha", project=a)
    # s1's session default survived s2's and its own per-call hints
    assert mgr.active_root == a
    assert _as_session("s1", lambda: mgr.active_root) == b


def test_concurrent_threads_different_sessions(two_projects):
    mgr, a, b = two_projects
    errors: list[str] = []

    def worker(sid, root, sym):
        tok = set_session_id(sid)
        try:
            server_state.noter_racine_active(root)
            for _ in range(30):
                if mgr.active_root != root:
                    errors.append(f"{sid} saw {mgr.active_root}")
                out = srv._dispatch_tool("find_symbol", {"name": sym}, "")
                if "mod.py" not in out[0].text:
                    errors.append(f"{sid} lost {sym}")
        finally:
            reset_session_id(tok)

    ts = [threading.Thread(target=worker, args=("s1", a, "only_in_alpha")),
          threading.Thread(target=worker, args=("s2", b, "only_in_beta"))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors


def test_session_roots_are_bounded(two_projects, monkeypatch):
    mgr, a, _ = two_projects
    monkeypatch.setattr("token_savior.slot_manager._MAX_SESSION_ROOTS", 3)
    for i in range(10):
        _as_session(f"s{i}", setattr, mgr, "active_root", a)
    assert len(mgr._session_roots) == 3


# -- HTTP transport -------------------------------------------------------------

mcp_http = pytest.importorskip(
    "mcp.client.streamable_http",
    reason="MCP SDK without Streamable HTTP support: HTTP transport tests skipped",
)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Live:
    def __init__(self, token=None):
        import uvicorn
        from mcp.server import Server

        from token_savior.http_transport import build_app

        if srv._sdk_mcp_majeur() >= 2:
            self.server = srv._serveur_sdk2()
        else:
            self.server = Server("ts-test")
            self.server.list_tools()(srv.list_tools)
            self.server.call_tool()(srv.call_tool)
        server_state._server_singleton = self.server  # request_context lookup
        self.port = _free_port()
        app = build_app(self.server, token, "127.0.0.1")
        self.uv = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.uv.run, daemon=True)

    def __enter__(self):
        srv._SESSION_SCOPED = True
        self.thread.start()
        for _ in range(100):
            if self.uv.started:
                break
            time.sleep(0.05)
        assert self.uv.started
        return self

    def __exit__(self, *exc):
        srv._SESSION_SCOPED = False
        self.uv.should_exit = True
        self.thread.join(5)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/mcp"


@pytest.fixture
def live(two_projects, monkeypatch):
    monkeypatch.setattr(server_state, "_server_singleton", None)
    with _Live() as lv:
        yield lv
    server_state._server_singleton = None


async def _open(stack, url):
    from mcp import ClientSession
    try:
        from mcp.client.streamable_http import streamable_http_client as client
    except ImportError:  # older SDK 1.x
        from mcp.client.streamable_http import streamablehttp_client as client

    r, w, *_ = await stack.enter_async_context(client(url))
    cs = await stack.enter_async_context(ClientSession(r, w))
    await cs.initialize()
    return cs


def test_http_initialize_and_tools_list(live):
    async def go():
        async with AsyncExitStack() as st:
            cs = await _open(st, live.url)
            return {t.name for t in (await cs.list_tools()).tools}

    names = asyncio.run(go())
    assert {"switch_project", "find_symbol"} <= names


def test_http_two_sessions_different_projects(live, two_projects):
    mgr, a, b = two_projects
    mgr.active_root = a

    async def go():
        txt = lambda r: "".join(c.text for c in r.content)
        async with AsyncExitStack() as st:
            c1 = await _open(st, live.url)
            c2 = await _open(st, live.url)
            await c1.call_tool("switch_project", {"name": b})
            r1 = txt(await c1.call_tool("find_symbol", {"name": "only_in_beta"}))
            r2 = txt(await c2.call_tool("find_symbol", {"name": "only_in_alpha"}))
            r2b = txt(await c2.call_tool(
                "find_symbol", {"name": "only_in_beta", "project": b}))
            # session 1 unaffected by session 2's per-call hint
            r1b = txt(await c1.call_tool("find_symbol", {"name": "only_in_beta"}))
            return r1, r2, r2b, r1b

    r1, r2, r2b, r1b = asyncio.run(go())
    assert "mod.py" in r1 and "mod.py" in r2 and "mod.py" in r2b and "mod.py" in r1b
    assert mgr.active_root == a


def test_http_bearer_token(two_projects, monkeypatch):
    import httpx

    monkeypatch.setattr(server_state, "_server_singleton", None)
    with _Live(token="s3cret") as lv:
        body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"}}}
        h = {"accept": "application/json, text/event-stream",
             "content-type": "application/json"}
        assert httpx.post(lv.url, json=body, headers=h).status_code == 401
        bad = httpx.post(lv.url, json=body, headers={**h, "authorization": "Bearer nope"})
        assert bad.status_code == 401
        ok = httpx.post(lv.url, json=body, headers={**h, "authorization": "Bearer s3cret"})
        assert ok.status_code == 200
    server_state._server_singleton = None


# -- stateless mode (#123) ----------------------------------------------------

@pytest.fixture
def stateless_on(monkeypatch):
    from token_savior import slot_manager

    monkeypatch.setattr(slot_manager, "_STATELESS", True)
    yield


def _texte(res):
    return "".join(getattr(c, "text", "") for c in res)


def test_stateless_requires_project(two_projects, stateless_on):
    mgr, a, _b = two_projects
    out = _texte(srv._dispatch_tool("find_symbol", {"name": "only_in_alpha"}, ""))
    assert "stateless mode" in out
    out = _texte(srv._dispatch_tool("find_symbol", {"name": "only_in_alpha", "project": a}, ""))
    assert "mod.py" in out
    assert mgr.active_root == ""          # the hint promoted nothing


def test_stateless_refuses_switch_project_and_ignores_defaults(two_projects, stateless_on):
    mgr, a, b = two_projects
    out = _texte(srv._dispatch_tool("switch_project", {"name": b}, ""))
    assert "stateless mode" in out
    mgr.active_root = a                    # setter is a no-op
    assert mgr.active_root == ""


def test_stateless_flag_parsing():
    assert srv.parse_transport_args(["--stateless"], env={}).stateless is True
    assert srv.parse_transport_args([], env={"TOKEN_SAVIOR_STATELESS": "1"}).stateless is True
    assert srv.parse_transport_args([], env={}).stateless is False
    ns = srv.parse_transport_args(["--slot-idle-minutes", "5"], env={})
    assert ns.slot_idle_minutes == 5.0


# -- idle slot eviction (#123) ------------------------------------------------

def test_evict_idle_unloads_and_reloads(two_projects):
    mgr, a, b = two_projects
    for root in (a, b):
        srv._dispatch_tool("find_symbol", {"name": "only_in_alpha", "project": root}, "")
    assert mgr.projects[a].indexer is not None and mgr.projects[b].indexer is not None
    gen = mgr.projects[a].cache_gen
    t = time.monotonic()
    mgr._last_used[a] = t - 3600
    mgr._last_used[b] = t
    assert mgr.evict_idle(600, now=t) == [a]
    assert mgr.projects[a].indexer is None and mgr.projects[a].query_fns is None
    assert mgr.projects[a].cache_gen > gen
    assert mgr.projects[b].indexer is not None
    assert a in mgr.projects               # still registered
    out = _texte(srv._dispatch_tool("find_symbol", {"name": "only_in_alpha", "project": a}, ""))
    assert "mod.py" in out                 # reloaded on demand
    assert mgr.evict_idle(0) == []         # 0 disables


def test_eviction_defaults_and_ts_execute_guard(two_projects, monkeypatch):
    mgr, a, b = two_projects
    monkeypatch.delenv("TOKEN_SAVIOR_SLOT_IDLE_MINUTES", raising=False)
    monkeypatch.setattr(srv, "_SLOT_IDLE_MINUTES", None)
    monkeypatch.setattr(srv, "_SESSION_SCOPED", False)
    assert srv._slot_idle_seconds() == 0           # stdio: off
    monkeypatch.setattr(srv, "_SESSION_SCOPED", True)
    assert srv._slot_idle_seconds() == 1800        # shared: 30 min
    monkeypatch.setenv("TOKEN_SAVIOR_SLOT_IDLE_MINUTES", "1")
    assert srv._slot_idle_seconds() == 60

    srv._dispatch_tool("find_symbol", {"name": "only_in_alpha", "project": a}, "")
    t = time.monotonic()
    mgr._last_used[a] = t - 3600
    monkeypatch.setattr(srv, "_last_evict_check", 0.0)
    monkeypatch.setattr(srv, "_ts_execute_running", 1)
    assert srv._evict_idle_slots(now=t) == []      # never under a running script
    monkeypatch.setattr(srv, "_ts_execute_running", 0)
    assert srv._evict_idle_slots(now=t) == [a]
    mgr._last_used[b] = t - 3600
    assert srv._evict_idle_slots(now=t + 1) == []  # throttled to once a minute
