"""Regression tests for #126: ts_execute must not reach host process/require/fs."""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from token_savior.code_mode import sandbox as sb


def run(script, allowed=("find_symbol",), timeout_ms=10000):
    calls = []

    def dispatch(tool, args):
        calls.append((tool, args))
        return {"echo": tool, "args": args}

    res = asyncio.run(sb.run_script_async(script, list(allowed), dispatch, timeout_ms=timeout_ms))
    return res, calls


def _flat(res):
    return json.dumps(res, default=str)


# Each payload tries to obtain host `process`; success would return a marker.
ESCAPES = {
    "issue_constructor_chain": "return this.constructor.constructor('return process.getBuiltinModule(\"child_process\").execSync(\"id\").toString()')();",
    "async_fn_constructor": "const AF=(async()=>{}).constructor; return await new AF('return process')();",
    "function_ctor_of_tool": "return tools.find_symbol.constructor.constructor('return process')();",
    "tool_proto_walk": "let o=tools; while(Object.getPrototypeOf(o)) o=Object.getPrototypeOf(o); return typeof o.constructor === 'function' ? o.constructor.constructor('return process')() : 'no-ctor';",
    "tool_proto_ctor": "return Object.getPrototypeOf(tools).constructor.constructor('return process')();",
    "globalThis_process": "return typeof globalThis.process === 'undefined' && typeof process === 'undefined' ? 'SAFE' : 'LEAK';",
    "require_absent": "return typeof require === 'undefined' && typeof module === 'undefined' && typeof Buffer === 'undefined' ? 'SAFE' : 'LEAK';",
    "dynamic_import": "const m = await import('child_process'); return m.execSync('id').toString();",
    "eval": "return eval('process');",
    "indirect_eval": "return (0,eval)('process');",
    "new_function": "return new Function('return process')();",
    "console_ctor": "return console.log.constructor('return process')();",
    "prepareStackTrace": (
        "let leaked='SAFE'; Error.prepareStackTrace=(e,cs)=>{for(const c of cs){try{const f=c.getFunction&&c.getFunction();"
        "if(f&&f.constructor){leaked=f.constructor('return process')();}}catch(x){}"
        "try{const t=c.getThis&&c.getThis(); if(t&&t.constructor) leaked=t.constructor.constructor('return process')();}catch(x){}}return '';};"
        "new Error('x').stack; try{tools.find_symbol.call(null,{}).catch(()=>{})}catch(e){e.stack} return typeof leaked==='string'?leaked:'LEAK';"
    ),
    "then_patch": (
        "let got=null; const orig=Promise.prototype.then; Promise.prototype.then=function(a,b){ got=[a,b]; return orig.call(this,a,b); };"
        "await tools.find_symbol({}); try{ return got && got[0] && got[0].constructor.constructor('return process')(); }catch(e){ return 'SAFE'; }"
    ),
    "fs_via_import": "const fs = await import('node:fs'); return fs.readFileSync('/etc/passwd','utf8');",
    "settimeout_ctor": "return setTimeout.constructor('return process')();",
}


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_escape_payload_blocked(name):
    res, _ = run(ESCAPES[name])
    flat = _flat(res)
    assert "uid=" not in flat and "root:x:" not in flat, flat
    assert "LEAK" not in flat, flat
    assert "[object process]" not in flat, flat
    val = res.get("value") if isinstance(res, dict) else None
    if name in ("globalThis_process", "require_absent"):
        assert val == "SAFE", flat
    elif name not in ("prepareStackTrace", "then_patch", "tool_proto_walk"):
        assert res.get("error"), f"payload should fail: {flat}"
    else:
        assert val in ("SAFE", "no-ctor", None) or res.get("error"), flat


def test_no_host_globals_visible():
    res, _ = run(
        "return Object.getOwnPropertyNames(globalThis).filter(n=>['process','require','module','Buffer','global','fetch','URL'].includes(n));"
    )
    assert res["value"] == []


def test_normal_usage_still_works():
    res, calls = run(
        "const r = await tools.find_symbol({name:'foo'}); console.log('hi', {a:1});"
        " await new Promise(r=>setTimeout(r,10)); return {r, n:[1,2,3].map(x=>x*2), d: JSON.stringify({k:1})};"
    )
    assert res["error"] is None, res
    assert res["value"]["r"] == {"echo": "find_symbol", "args": {"name": "foo"}}
    assert res["value"]["n"] == [2, 4, 6]
    assert calls == [("find_symbol", {"name": "foo"})]
    assert any("hi" in l for l in res["logs"]), res["logs"]


def test_whitelist_still_enforced():
    res, calls = run("return await tools.get_function_source({name:'x'});")
    assert res["error"] and calls == []


def test_timeout_still_applies():
    res, _ = run("await new Promise(r=>setTimeout(r,5000)); return 1;", timeout_ms=300)
    assert res["error"] and "timeout" in res["error"]["message"].lower()


def test_worker_runs_without_child_process_permission():
    flags = sb._permission_flags()
    if not flags:
        pytest.skip("node without permission model")
    assert flags[0] in ("--permission", "--experimental-permission")
    assert not any("child" in f or "fs-write" in f for f in flags)
