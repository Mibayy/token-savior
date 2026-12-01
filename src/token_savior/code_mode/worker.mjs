#!/usr/bin/env node
// Token Savior Code Mode warm worker.
//
// Long-lived process. Reads exec requests from stdin and runs each user
// script in an isolated `vm` context so globals do not leak between calls.
//
// Stdio protocol (line-delimited JSON):
//   parent -> worker: {type:"exec",   exec_id, script_b64, allowed_tools}
//                     {type:"result", id, value}             // tool reply
//                     {type:"error",  id, error}             // tool reply error
//                     {type:"shutdown"}
//   worker -> parent: {type:"ready"}                         // emitted once at boot
//                     {type:"call",   id, tool, args}        // tool dispatch
//                     {type:"log",    exec_id, level, value} // console.* output
//                     {type:"final",  exec_id, value}        // script success
//                     {type:"error",  exec_id, message, stack} // script failure
//
// `id` (tool-call id) is independent from `exec_id` (script id). Both are
// monotonic integers. Only one exec runs at a time.

import readline from 'node:readline';
import vm from 'node:vm';

const rl = readline.createInterface({ input: process.stdin, terminal: false });

// Tool-call bookkeeping. `pending` maps id -> {resolve, reject}.
const pending = new Map();
let nextCallId = 1;

// Current exec context (set in handleExec).
let currentExecId = null;

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}

// ---------------------------------------------------------------------------
// Sandbox design (issue #126)
//
// The user script runs in a vm context created from a null-prototype object
// with string code generation disabled. NO host-realm object or function is
// ever placed in the context: any host function exposes `.constructor`, whose
// chain reaches the host `Function` and therefore `process`.
//
// Instead, a bootstrap script is run INSIDE the context. It receives exactly
// one host function (`bridge`) as a parameter of a strict-mode closure, builds
// the `tools` facade / console / timers out of in-context objects, and only
// ever passes primitive strings through the bridge. Results come back through
// an in-context `deliver` function owned by the host. The user script cannot
// reach the closure variable `bridge`.
// ---------------------------------------------------------------------------

const BOOTSTRAP = `(function (bridge, toolNames) {
  'use strict';
  const stringify = JSON.stringify;
  const parse = JSON.parse;
  const PromiseC = Promise;
  const thenOf = Promise.prototype.then;
  const callWithThis = Function.prototype.call;
  const pend = new Map();
  const timers = new Map();
  const ser = (a) => {
    if (typeof a === 'string') return a;
    try { const r = stringify(a); return r === undefined ? String(a) : r; }
    catch (e) { return String(a); }
  };
  const mk = (level) => (...args) => {
    bridge('log', level, args.map(ser).join(' '));
  };
  const tools = {};
  for (const name of toolNames) {
    tools[name] = (args) => new PromiseC((resolve, reject) => {
      let payload;
      try { payload = stringify(args === undefined ? {} : args); }
      catch (e) { reject(new Error('tool args not serializable')); return; }
      const id = bridge('call', name, payload === undefined ? '{}' : payload);
      pend.set(id, { resolve, reject });
    });
  }
  Object.freeze(tools);
  const consoleObj = { log: mk('info'), error: mk('error'), warn: mk('warn'),
                       info: mk('info'), debug: mk('debug') };
  globalThis.tools = tools;
  globalThis.console = consoleObj;
  globalThis.setTimeout = (fn, ms) => {
    const id = bridge('timer', String(Number(ms) || 0), '');
    timers.set(id, fn);
    return id;
  };
  globalThis.clearTimeout = (id) => { timers.delete(id); bridge('cleartimer', String(id), ''); };
  const deliver = (kind, id, payload) => {
    if (kind === 'timer') {
      const fn = timers.get(id);
      timers.delete(id);
      if (typeof fn === 'function') fn();
      return;
    }
    const p = pend.get(id);
    if (!p) return;
    pend.delete(id);
    if (kind === 'result') p.resolve(parse(payload));
    else p.reject(new Error(payload));
  };
  // Settle a script promise without the host ever touching it.
  const track = (promise) => {
    callWithThis.call(thenOf, promise,
      (v) => {
        let out;
        try { out = v === undefined ? 'null' : stringify(v); } catch (e) { bridge('error', 'result not serializable: ' + String(e), ''); return; }
        bridge('final', out === undefined ? 'null' : out, '');
      },
      (err) => {
        let msg = '', stack = '';
        try { msg = String(err && err.message ? err.message : err); stack = String(err && err.stack ? err.stack : ''); } catch (e) { msg = 'error'; }
        bridge('error', msg, stack);
      });
  };
  return [deliver, track];
})`;

function createSandbox(execId, allowed) {
  const sandbox = Object.create(null);
  const context = vm.createContext(sandbox, {
    name: `ts_execute_${execId}`,
    codeGeneration: { strings: false, wasm: false },
  });
  const timerHandles = new Map();
  let nextTimerId = 1;
  let deliver;
  const settle = { done: false };

  const finishExec = () => {
    settle.done = true;
    for (const h of timerHandles.values()) clearTimeout(h);
    timerHandles.clear();
    pending.clear();
  };

  const bridge = (kind, a, b) => {
    // Only primitives cross; every branch returns a number/undefined.
    try {
      kind = String(kind); a = String(a); b = String(b);
      if (kind === 'log') {
        emit({ type: 'log', exec_id: execId, level: a, value: b });
      } else if (kind === 'call') {
        const id = nextCallId++;
        pending.set(id, true);
        emit({ type: 'call', id, tool: a, args: JSON.parse(b) });
        return id;
      } else if (kind === 'timer') {
        const id = nextTimerId++;
        const h = setTimeout(() => {
          timerHandles.delete(id);
          try { deliver('timer', id, ''); } catch {}
        }, Math.max(0, Number(a) || 0));
        timerHandles.set(id, h);
        return id;
      } else if (kind === 'cleartimer') {
        const h = timerHandles.get(Number(a));
        if (h) clearTimeout(h);
        timerHandles.delete(Number(a));
      } else if (kind === 'final') {
        finishExec();
        emit({ type: 'final', exec_id: execId, value: JSON.parse(a) });
      } else if (kind === 'error') {
        finishExec();
        emit({ type: 'error', exec_id: execId, message: a, stack: b });
      }
    } catch (err) {
      emit({ type: 'error', exec_id: execId, message: 'bridge failure: ' + String(err && err.message), stack: '' });
    }
    return undefined;
  };

  const boot = new vm.Script(BOOTSTRAP, { filename: 'ts_execute_bootstrap.js' }).runInContext(context);
  const [deliverFn, track] = boot(bridge, allowed.map(String));
  deliver = deliverFn;
  return { context, deliver: (k, i, p) => deliver(k, i, p), track, timerHandles, settle };
}

let currentSandbox = null;

function handleExec(msg) {
  const execId = msg.exec_id;
  currentExecId = execId;
  const allowed = Array.isArray(msg.allowed_tools) ? msg.allowed_tools : [];
  const userBody = Buffer.from(msg.script_b64 || '', 'base64').toString('utf8');
  try {
    const sb = createSandbox(execId, allowed);
    currentSandbox = sb;
    const wrapped = `(async () => {\n${userBody}\n})()`;
    const script = new vm.Script(wrapped, { filename: `ts_execute_${execId}.js` });
    const promise = script.runInContext(sb.context);
    sb.track(promise);
  } catch (err) {
    emit({
      type: 'error',
      exec_id: execId,
      message: String(err && err.message ? err.message : err),
      stack: err && err.stack ? String(err.stack) : '',
    });
  }
}

rl.on('line', (line) => {
  if (!line) return;
  let msg;
  try {
    msg = JSON.parse(line);
  } catch {
    return;
  }
  const t = msg.type;
  if (t === 'result' || t === 'error') {
    // Tool-call reply (id refers to a tools.* dispatch).
    if (msg.id == null) return;
    if (!pending.has(msg.id) || !currentSandbox) return;
    pending.delete(msg.id);
    try {
      if (t === 'result') {
        const json = JSON.stringify(msg.value === undefined ? null : msg.value);
        currentSandbox.deliver('result', msg.id, json);
      } else {
        currentSandbox.deliver('error', msg.id, String(msg.error || 'tool error'));
      }
    } catch (err) {
      emit({ type: 'error', exec_id: currentExecId, message: 'deliver failure: ' + String(err && err.message), stack: '' });
    }
  } else if (t === 'exec') {
    // Fire-and-forget; the script's lifecycle is its own promise chain.
    handleExec(msg);
  } else if (t === 'shutdown') {
    process.exit(0);
  }
});

rl.on('close', () => {
  // Parent closed stdin → graceful exit.
  process.exit(0);
});

emit({ type: 'ready' });
