"""`toprope-proxy`: a declaration's rules in front of an existing MCP server (ADR-0052).

An agent connects to the proxy instead of the server it used. The proxy offers the upstream tools
its binding names, with their own names and input schemas, and nothing else:

- a **gated** tool is a declared action. The kernel decides first (actor, preconditions, the
  transition cell, outcome rules); a refusal never reaches the server. An allowed call is the
  action's `call: mcp:<tool>` effect (ADR-0028), sent once by its effect id; the server's answer
  comes back through the reply action, and is what the agent receives. The call is recorded as sent
  before it is sent, so one the proxy died in is unknown, not sent again (ADR-0074 §2);
- a **read** tool (`read: true`) passes through, recorded in the audit log, not gated;
- a tool with no binding is not offered.

The binding (YAML):

    upstream: {command: [python, server.py]}        # or {url: https://…/mcp}
    # a command may add `env: {NAME: value}` and `pass_env: [SECRET]` (taken from the proxy's environment);
    # a tool may add `text_numbers: true` when its server sends numbers as text (`"qty": "10"`)
    tools:
      refund_order:
        action: refund                               # the declared action this tool is
        target: order_id                             # the argument naming the object (or `new_id:`, or
                                                     # `target_value: <id>` for a tool with no such argument)
        params: {amount: amount}                     # action param: tool argument (default: same names)
        result: {refund_id: string}                  # fields of the answer the reply may take
        load: get_order                              # an order the gate has not seen: read it here
      get_order: {read: true}
      list_orders: {read: true}
    # `upstream: {…, screen: true}` says the server works a screen (ADR-0074 §3): what it answers is not
    # taken as the result, only a read-back is. `read_back` may then add `unchanged: [fields]`, and
    # `done` may compare with `before`, the object as it was before the call
    # `read_back: {…, settle_after: 5s}` says how long the server may still work on a call after its answer is
    # lost: an object as before the call, that long after, means that it did not happen
    # `sync: {Order: {…, items: orders, page: page, pages: pages, query: true}}` names the list's field and its pages, and offers
    # `list_orders_query`: one question over the whole list, answered at the gate (ADR-0076)
    # `before_sums: true` there reads the whole list before each call whose rules add up its objects with `sum()`, each call of a batch too,
    # and records it, links included: a total then holds what was changed outside the gate too (ADR-0077)
    # a tool with `batch: true` is offered as `<tool>_batch` too: one request with many calls, each decided and
    # sent by itself, in order (ADR-0075)
    # `upstream: {…, parallel: true}` says the server takes several calls at once: without it, one at a time
    sync: {Order: {list: list_orders, id: order_id}}    # read the server's objects: `toprope-proxy --sync` (ADR-0062)
    confirmed: {by: dana, at: "2026-11-10T09:00:00+00:00", sha256: 3f…}   # written by --confirm-binding

A binding is served only with a person's confirmation record whose `sha256` is the hash of its
`upstream` and `tools` as they are now (`Binding.digest`): one no person confirmed, or one changed
since, is refused until a person confirms it again (`toprope-proxy --confirm-binding`, ADR-0052 §7).
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..decl.reads import sums_deciding
from ..errors import fixed
from ..expr.deps import paths_read
from ..kernel import UPSTREAM, Service, register_upstream
from ..kernel.services import KernelServices, NotSent
from ..types import Outcome
from .lists import QUERY, ListError, ask, check_shape, describe, read_known, read_whole, tool_problems
from .locks import Gate, StillRunning, StoreLock

LONGEST = 120.0   # seconds the proxy waits for one answer of the server
LOOK = 10.0       # seconds one read may take when the proxy looks by itself for what a call did
PATIENCE = 10.0   # seconds a call that got no answer may wait for its `settle_after` before the agent is told
BATCH = "_batch"     # the tool that takes many calls of `<tool>` (ADR-0075)
MOST = 100           # calls in one such request
AT_ONCE = 60.0       # seconds after which such a request starts no new call
RUN = "run"       # the argument an executor's tools take the run's id in, when the binding names `run_status`
JSON_TYPES = {"string": "string", "integer": "integer", "number": "number", "boolean": "boolean"}


@dataclass
class ToolBinding:
    name: str
    read: bool = False
    action: str | None = None
    target: str | None = None          # the argument that names the object the action targets
    new_id: str | None = None          # for a creating action: the argument that names the new object
    target_value: str | None = None    # for a tool whose arguments name no object: the one object it acts on
    text_numbers: bool = False         # the server sends numbers and booleans as text: read them as the declared type
    params: dict[str, str] = field(default_factory=dict)   # action param -> tool argument
    result: dict[str, str] = field(default_factory=dict)   # answer field -> service type
    hidden: set[str] = field(default_factory=set)          # optional arguments the gate never sees: not offered
    load: str | None = None            # a read tool that returns an object the gate has not seen yet
    # {tool, done, settle_after}: how to find out an unknown outcome (ADR-0062 §3); for a screen also
    # `unchanged` (ADR-0074 §3)
    read_back: dict[str, Any] | None = None
    batch: bool = False                # also offer `<tool>_batch`: many calls, each decided by itself (ADR-0075)


def digest(upstream: Any, tools: Any, sync: Any = None) -> str:
    """The hash a confirmation records: the binding's `upstream`, `tools` and `sync` as data, so
    comments and layout do not count, and any change to what is bound does. A binding with no
    `sync` hashes as it did before `sync` existed."""
    data = {"upstream": upstream, "tools": tools, **({"sync": sync} if sync else {})}
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Binding:
    upstream: dict[str, Any]
    tools: dict[str, ToolBinding]
    digest: str = ""                   # of `upstream`, `tools` and `sync` as loaded
    confirmed: dict[str, Any] | None = None   # {by, at, sha256}: who confirmed which content
    # object type -> {list, id} (ADR-0062 §1), and {items, page, pages, query} (ADR-0076)
    sync: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def screen(self) -> bool:
        """The upstream works a system's screen: only a read-back settles its calls (ADR-0074 §3)."""
        return self.upstream.get("screen") is True

    @property
    def parallel(self) -> bool:
        """Whether the server takes several calls at once (ADR-0074 stage 2b)."""
        return self.upstream.get("parallel") is True

    @property
    def run_status(self) -> str | None:
        """The executor's tool that says whether a run ended (ADR-0074 §3, stage 2)."""
        return self.upstream.get("run_status")

    def unconfirmed(self) -> str | None:
        """Why the binding may not be served, or None when a person confirmed it as it is."""
        c = self.confirmed
        if not c:
            return "no person has confirmed the binding"
        if c.get("sha256") != self.digest:
            return f"the binding changed after {c.get('by')} confirmed it at {c.get('at')}"
        if self.screen and not str(c.get("terms") or "").strip():
            return "no person has recorded that this system's terms allow automated use of its screens (ADR-0074 §7)"
        return None

    @classmethod
    def load(cls, path: str | Path) -> Binding:
        from ..decl import load_yaml
        try:
            data = load_yaml(Path(path).read_text()) or {}
        except OSError as e:
            raise SystemExit(fixed(f"cannot read the binding {path}: {e.strerror}", "give the binding's YAML file")) from None
        if not isinstance(data, dict) or not isinstance(data.get("upstream"), dict) or not isinstance(data.get("tools"), dict):
            raise SystemExit(fixed(f"the binding {path} needs `upstream:` and `tools:` mappings",
                                   "see `toprope-proxy --help` for the binding's shape"))
        up = data["upstream"]
        if ("command" in up) == ("url" in up):
            raise SystemExit(fixed(f"the binding {path}: `upstream` has exactly one of `command` or `url`",
                                   "give `command: [program, args…]` for stdio, or `url:` for streamable HTTP"))
        pe = up.get("pass_env", [])
        if not (isinstance(pe, list) and all(isinstance(x, str) and x for x in pe)) or (pe and "url" in up):
            raise SystemExit(fixed(f"the binding {path}: `upstream.pass_env` is a list of variable names, for a `command`",
                                   "list the names whose values the server reads from the proxy's environment, "
                                   "e.g. `pass_env: [API_KEY]`; never write the values in the binding"))
        if not isinstance(up.get("screen", False), bool):
            raise SystemExit(fixed(f"the binding {path}: `upstream.screen` is true or false",
                                   "write `screen: true` for a server that works a system's screen, or leave it out"))
        if "run_status" in up and not (up.get("screen") is True and isinstance(up["run_status"], str) and up["run_status"]):
            raise SystemExit(fixed(f"the binding {path}: `upstream.run_status` names a tool, for a `screen: true` server",
                                   "name the executor's tool that says whether a run ended, or leave it out"))
        if not isinstance(up.get("parallel", False), bool) or (up.get("parallel") and up.get("screen")):
            raise SystemExit(fixed(f"the binding {path}: `upstream.parallel` is true or false, and not for a `screen: true` server",
                                   "write `parallel: true` only for a server that takes several calls at once; a screen "
                                   "works one at a time"))
        extra = sorted(set(map(str, data)) - {"upstream", "tools", "confirmed", "sync"})
        if extra:
            raise SystemExit(fixed(f"the binding {path} has unknown key(s) {', '.join(extra)}",
                                   "keep only `upstream`, `tools`, `sync` and the `confirmed` record `toprope-proxy "
                                   "--confirm-binding` writes"))
        sync = data.get("sync") or {}
        if not isinstance(sync, dict):
            raise SystemExit(fixed(f"the binding {path}: `sync` maps an object type to `{{list: <read tool>, id: <field>}}`",
                                   "give each object type the read tool that lists them and the field that holds the id"))
        for obj, spec in sync.items():
            try:
                check_shape(str(obj), spec)
            except ValueError as e:
                raise SystemExit(f"the binding {path}: {e}") from None
        conf = data.get("confirmed")
        if conf is not None and not (isinstance(conf, dict) and {"by", "at", "sha256"} <= set(conf)):
            raise SystemExit(fixed(f"the binding {path}: `confirmed` is not a confirmation record",
                                   "remove it, and let a person confirm with `toprope-proxy --confirm-binding`"))
        tools = {}
        known = {"read", "action", "target", "new_id", "target_value", "text_numbers", "params", "result",
                 "load", "read_back", "batch"}   # `hidden` is computed
        for name, spec in data["tools"].items():
            spec = spec or {}
            bad = sorted(set(spec) - known) if isinstance(spec, dict) else ["(not a mapping)"]
            if bad:
                raise SystemExit(fixed(f"the binding {path}: tool {name} has unknown key(s) {', '.join(bad)}",
                                       f"use only the keys {', '.join(sorted(known))}"))
            tb = ToolBinding(str(name), **spec)
            if tb.read_back is not None and not (isinstance(tb.read_back, dict) and {"tool", "done"} <= set(tb.read_back)
                                                 <= {"tool", "done", "unchanged", "settle_after"}):
                raise SystemExit(fixed(f"the binding {path}: tool {name}'s `read_back` is `{{tool: <read tool>, done: <check>}}`",
                                       "name the read tool that shows whether the call happened, and the check over "
                                       "`answer` and `params` that says it did; for a screen, also `unchanged` and "
                                       "`settle_after`"))
            if not isinstance(tb.batch, bool):
                raise SystemExit(fixed(f"the binding {path}: tool {name}'s `batch` is not true or false",
                                       f"write `batch: true` to offer {name}{BATCH} too, or leave it out"))
            keep = (tb.read_back or {}).get("unchanged", [])
            if not (isinstance(keep, list) and all(isinstance(x, str) and x for x in keep)):
                raise SystemExit(fixed(f"the binding {path}: tool {name}'s `unchanged` is a list of fields",
                                       "list the read tool's fields the call must leave as they were, e.g. `[title]`"))
            if "settle_after" in (tb.read_back or {}) and duration(tb.read_back["settle_after"]) is None:
                raise SystemExit(fixed(f"the binding {path}: tool {name}'s `settle_after` is not a time",
                                       "write how long the system may take to show a change, e.g. `30s`, `2m` or `1h`"))
            if tb.read == bool(tb.action):
                raise SystemExit(fixed(f"the binding {path}: tool {name} is either `read: true` or an `action`",
                                       "bind it to a declared action, or mark it read-only"))
            if tb.action and sum(bool(x) for x in (tb.target, tb.new_id, tb.target_value)) != 1:
                raise SystemExit(fixed(f"the binding {path}: tool {name} names exactly one of `target` or `new_id`, "
                                       "or `target_value` for a tool with no object argument",
                                       "name the argument that identifies the object, or with `target_value:` the one "
                                       "object a tool without such an argument acts on"))
            tools[str(name)] = tb
        return cls(up, tools, digest(up, data["tools"], sync), conf, {str(k): dict(v) for k, v in sync.items()})


def duration(value: Any) -> float | None:
    """`30s`, `2m` or `1h` in seconds, or None if it is not one."""
    m = re.fullmatch(r"(\d+)([smh])", value) if isinstance(value, str) else None
    return int(m[1]) * {"s": 1, "m": 60, "h": 3600}[m[2]] if m else None


def stdio_params(spec: dict[str, Any], environ: Any = None) -> Any:
    """How to start a `command` upstream. The server gets the binding's `env`, and the value of
    each name in `pass_env` from the proxy's own environment, so a secret is never written in the
    binding (whose content a person confirms and git keeps)."""
    from mcp import StdioServerParameters
    environ = os.environ if environ is None else environ
    cmd = [str(x) for x in spec["command"]]
    env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
    missing = [n for n in spec.get("pass_env") or [] if n not in environ]
    if missing:
        raise SystemExit(fixed(f"the binding passes {', '.join(missing)} to the server, and the proxy's environment "
                               "does not set it", f"set {', '.join(missing)} before starting the proxy"))
    env.update({n: environ[n] for n in spec.get("pass_env") or []})
    return StdioServerParameters(command=cmd[0], args=cmd[1:], env=env or None)


class Upstream:
    """One MCP client session to the upstream server, on its own event loop thread, so the
    synchronous kernel can call it."""

    wait = 120.0                                                 # seconds a call may take to answer

    def __init__(self, target: Any):
        from mcp import Client
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        ready = threading.Event()

        async def session() -> None:
            self._stop = asyncio.Event()
            async with Client(target) as c:
                self.client = c
                ready.set()
                await self._stop.wait()

        self._session = asyncio.run_coroutine_threadsafe(session(), self._loop)
        for _ in range(600):                                     # up to a minute, unless the session fails first
            if ready.wait(0.1) or self._session.done():
                break
        if not ready.is_set():
            why = "it did not answer within a minute"
            if self._session.done() and self._session.exception() is not None:
                e = self._session.exception()
                why = f"{type(e).__name__}: {e}"
            self._loop.call_soon_threadsafe(self._loop.stop)
            raise SystemExit(fixed(f"the upstream MCP server did not start: {why}",
                                   "check the binding's `upstream` command or URL, and that the server runs on its own"))

    @classmethod
    def open(cls, spec: dict[str, Any]) -> Upstream:
        if "url" in spec:
            return cls(str(spec["url"]))
        return cls(stdio_params(spec))

    def _run(self, coro: Any, timeout: float = LONGEST) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    def tools(self) -> dict[str, Any]:
        return {t.name: t for t in self._run(self.client.list_tools()).tools}

    def call(self, tool: str, args: dict[str, Any]) -> Any:
        return self._run(self.client.call_tool(tool, args), self.wait)

    def within(self, seconds: float) -> Upstream:
        """The same server, waited for no longer than this."""
        one = copy.copy(self)
        one.wait = min(self.wait, seconds)
        return one

    def close(self) -> None:
        try:
            self._loop.call_soon_threadsafe(self._stop.set)
            self._session.result(timeout=30)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(5)


def answer(res: Any) -> dict[str, Any]:
    """An upstream result as data: its structured content, or its text read as JSON, or the text."""
    sc = getattr(res, "structured_content", None)
    if isinstance(sc, dict):
        return sc
    text = "".join(getattr(c, "text", "") for c in getattr(res, "content", None) or [])
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"result": data}
    except ValueError:
        return {"result": text}


def typed(value: Any, kind: str | None) -> Any:
    """A server's value as the declared type, where it is the same value written as text: many
    APIs send numbers as strings (`"qty": "10"`). Anything else is returned as it is, so a check
    of its type still refuses it."""
    if not isinstance(value, str):
        return value
    v = value.strip()
    if kind == "integer" and v.isascii() and v.lstrip("+-").isdigit():
        try:
            return int(v)
        except ValueError:                 # `--5`
            return value
    if kind == "number":
        try:
            n = float(v)
        except ValueError:
            return value
        return n if n == n and n not in (float("inf"), float("-inf")) else value
    if kind == "boolean" and v.lower() in ("true", "false"):
        return v.lower() == "true"
    return value


class UpstreamServices(KernelServices):
    """Runs a declaration's `call: mcp:<tool>` effects against the upstream server. The full
    answer to each call is kept, by tool and inputs, for the proxy to hand back to the agent (the
    reply action takes only the fields the binding names)."""

    def __init__(self, upstream: Upstream, fallback: KernelServices | None = None):
        self.upstream, self.fallback = upstream, fallback
        self.last: dict[str, Any] = {}
        self.screen = False                    # the server works a screen: its word is not the result
        self.run_id: str | None = None         # of the call being sent, for a server that says whether a run ended
        self.text_numbers: set[str] = set()    # tools whose answers carry numbers as text (`text_numbers: true`)

    def run(self, service: str, inputs: dict[str, Any]) -> dict[str, Any]:
        if not service.startswith(UPSTREAM):
            if self.fallback is None:
                raise RuntimeError(fixed(f"no kernel services in this proxy for {service}",
                                         "call only `mcp:` tools from a declaration served by toprope-proxy"))
            return self.fallback.run(service, inputs)
        tool = service[len(UPSTREAM):]
        try:
            res = self.upstream.call(tool, {**inputs, RUN: self.run_id} if self.run_id else inputs)
        except Exception as e:                                    # no answer: it may or may not have acted
            from ..kernel.services import NoAnswer
            self.last[key(tool, inputs)] = e
            raise NoAnswer(f"{type(e).__name__}: {e}") from e
        self.last[key(tool, inputs)] = res
        data = answer(res)
        if self.screen:                                           # ADR-0074 §3
            said = getattr(res, "structured_content", None)
            if isinstance(said, dict) and said.get("submitted") is False:
                return {"ok": False, **_not_submitted(said)}
            from ..kernel.services import Unconfirmed
            failed = getattr(res, "is_error", False)              # an error may be a timeout on the executor's side
            raise Unconfirmed(str(data.get("result") or data)[:300] if failed else "", ended=not (failed and self.run_id))
        if getattr(res, "is_error", False):
            return {"ok": False, "error": str(data.get("result") or data)}
        if tool not in self.text_numbers:
            return {"ok": True, **data}
        from ..kernel import UPSTREAM_SERVICES
        types = UPSTREAM_SERVICES[service].result if service in UPSTREAM_SERVICES else {}
        return {"ok": True, **{k: typed(v, types.get(k)) for k, v in data.items()}}


class _Away:
    """The upstream for one call: the store is let go while it works, so that others go on."""

    def __init__(self, upstream: Any, gate: Gate):
        self._upstream, self._gate = upstream, gate

    def call(self, tool: str, args: dict[str, Any]) -> Any:
        with self._gate.away():
            return self._upstream.call(tool, args)

    def within(self, seconds: float) -> _Away:
        return _Away(self._upstream.within(seconds), self._gate)


@contextmanager
def _then_held(ex: Any) -> Iterator[None]:
    """Afterwards, take the reactions that were held behind a call the proxy has now settled by itself:
    nobody runs `--resolve` for it any more."""
    try:
        yield
    finally:
        if ex.looked:
            ex.looked = []
            ex.retry_held()


@contextmanager
def one_call(ex: Any, lock: Any) -> Iterator[Any]:
    """The execution one call through the gate goes with. Over a `StoreLock`, a copy of its own that
    holds the locks; over any other lock, `ex` itself, with the lock held throughout."""
    if not isinstance(lock, StoreLock):
        with lock:
            yield ex
        return
    with lock.calls(shared=ex.parallel) as gate:
        one = ex.for_call(gate) if ex.for_call is not None else ex.beside(gate)
        one.wait = lock.wait
        yield one


def key(tool: str, inputs: dict[str, Any]) -> str:
    return json.dumps([tool, inputs], sort_keys=True, default=str)


def _scalar(spec: Any) -> str | None:
    """A JSON schema a declaration can pass: a scalar type, or `anyOf` one scalar and null."""
    if not isinstance(spec, dict):
        return None
    if "type" in spec:
        return JSON_TYPES.get(str(spec["type"]))
    kinds = [s.get("type") for s in spec.get("anyOf") or [] if isinstance(s, dict)]
    rest = [k for k in kinds if k != "null"]
    return JSON_TYPES.get(str(rest[0])) if len(rest) == 1 and len(kinds) == len(spec.get("anyOf") or []) else None


def register(binding: Binding, tools: dict[str, Any], d: Any) -> list[str]:
    """Register each gated tool as a service, typed from the server's input schema, and decide
    what the agent is offered. Every argument the agent can send must be one the gate sees (the
    target, or an action param) and the call passes on (the effect's `with`); an optional one
    that is neither is not offered. Returns the problems, each with its fix."""
    problems = _run_status_problems(d, binding, tools) + tool_problems(binding.sync, binding.tools, tools)
    for name, tb in binding.tools.items():
        if name not in tools:
            problems.append(fixed(f"the binding names {name}, which the upstream server does not offer",
                                  f"use one of {', '.join(sorted(tools))}"))
            continue
        if tb.batch and f"{name}{BATCH}" in tools:
            problems.append(fixed(f"tool {name} has `batch: true`, but the server has a tool named {name}{BATCH} of its own",
                                  "leave `batch` out"))
        hint = getattr(getattr(tools[name], "annotations", None), "read_only_hint", None)
        if tb.read:
            if hint is not True:
                problems.append(fixed(f"the binding marks {name} read-only, but the server does not (readOnlyHint)",
                                      f"bind {name} to a declared action, or leave it out"))
            continue
        if tb.load and tb.load in tools and tb.target and tb.target not in ((tools[tb.load].input_schema or {}).get("properties") or {}):
            problems.append(fixed(f"tool {name} loads with {tb.load}, which takes no `{tb.target}` argument",
                                  f"name a read tool that takes `{tb.target}`, or drop `load:`"))
        problems += _read_back_problems(d, tb, tools)
        a = d.actions.get(tb.action)
        call = next((e for e in (a.effects if a else []) if e.call == f"{UPSTREAM}{name}"), None)
        if a is None or call is None:
            continue                                              # `check` names it
        schema = tools[name].input_schema or {}
        props, required = schema.get("properties") or {}, set(schema.get("required") or [])
        seen = {tb.new_id or tb.target} | {tb.params.get(p, p) for p in a.params}
        inputs: dict[str, str] = {}
        for arg, spec in props.items():
            if binding.run_status and arg == RUN:                 # the proxy fills it in
                tb.hidden.add(arg)
                continue
            if arg not in seen or arg not in call.with_:
                if arg in required:
                    problems.append(fixed(f"{name}.{arg} is required by the server, but the gate never checks it "
                                          f"or the call does not pass it on",
                                          f"map it to a param of {tb.action} (`params:`) and pass it in the effect's "
                                          f"`with`"))
                else:
                    tb.hidden.add(arg)
                continue
            t = _scalar(spec)
            if t is None:
                problems.append(fixed(f"{name}.{arg} is not a string, number or boolean",
                                      "bind a tool whose checked inputs are those, or leave the argument out"))
                continue
            inputs[arg] = t
        register_upstream(Service(f"{UPSTREAM}{name}", str(tools[name].description or name), inputs,
                                  dict(tb.result), frozenset(set(inputs) - required)))
    return problems


def _run_status_problems(d: Any, binding: Binding, tools: dict[str, Any]) -> list[str]:
    """What must hold for the proxy to ask an executor whether a run ended (ADR-0074 §3)."""
    name = binding.run_status
    if name is None:
        return []

    def takes_run(t: Any) -> bool:
        return RUN in ((t.input_schema or {}).get("properties") or {})
    problems, status = [], tools.get(name)
    if status is None or getattr(getattr(status, "annotations", None), "read_only_hint", None) is not True or not takes_run(status):
        problems.append(fixed(f"`run_status` names {name}, which is not a read-only tool of the server that takes `{RUN}`",
                              f"have the executor offer `{name}({RUN})`, marked read-only (readOnlyHint)"))
    for tn, tb in binding.tools.items():
        if tb.read or tn not in tools:
            continue
        a = d.actions.get(tb.action)
        call = next((e for e in (a.effects if a else []) if e.call == f"{UPSTREAM}{tn}"), None)
        if not takes_run(tools[tn]):
            problems.append(fixed(f"{tn} takes no `{RUN}`, so {name} could not say whether its run ended",
                                  f"have {tn} take the run's id as `{RUN}`, or leave `run_status` out"))
        elif RUN in {tb.target, *(tb.params.get(p, p) for p in (a.params if a else [])), *((call.with_ or {}) if call else {})}:
            problems.append(fixed(f"{tn} takes its `{RUN}` from the declaration, and the proxy fills it with the run's id",
                                  "give the tool's own argument another name"))
    return problems


def _read_back_problems(d: Any, tb: ToolBinding, tools: dict[str, Any]) -> list[str]:
    """What the server's own description says a tool's `read_back` could never do."""
    rb = tools.get(tb.read_back["tool"]) if tb.read_back else None
    if rb is None:
        return []                                                 # none, or `check` names it
    problems, arg = [], tb.new_id or tb.target
    if arg and arg not in ((rb.input_schema or {}).get("properties") or {}):
        problems.append(fixed(f"tool {tb.name} reads back with {rb.name}, which takes no `{arg}` argument",
                              f"name a read tool that takes `{arg}`"))
    a = d.actions.get(tb.action)
    call = next((e for e in (a.effects if a else []) if e.call == f"{UPSTREAM}{tb.name}"), None)
    reply = d.actions.get(call.reply) if call else None
    out = getattr(rb, "output_schema", None) or {}
    if reply is not None and out.get("properties") and not out.get("additionalProperties"):
        lacks = [p for p, spec in reply.params.items()
                 if not spec.optional and p not in ("ok", "error") and p not in out["properties"]]
        if lacks:
            problems.append(fixed(f"tool {tb.name} reads back with {rb.name}, whose answer has no {', '.join(lacks)}, "
                                  f"which {call.reply} requires",
                                  "read back with a tool that returns it, or make the param optional"))
    return problems


def check(d: Any, binding: Binding, *, confirmation: bool = True) -> list[str]:
    """What must hold between the declaration and the binding before anything is served.
    `confirmation=False` leaves out the binding's own confirmation, for `--confirm-binding`."""
    from ..decl import validate_domain
    from ..decl.provenance import proposed_elements
    from ..kernel import UPSTREAM_SERVICES
    problems = [fixed(f"{i.code} at {i.where}: {i.message}", "correct the declaration")
                for i in validate_domain(d) if i.severity == "error"]
    if confirmation and (why := binding.unconfirmed()):   # only what a person confirmed, as it is now, is enforced (ADR-0052 §7)
        problems.append(fixed(why, "a person reads it and confirms it: `toprope-proxy --confirm-binding` with the "
                                   "same --domain, --binding and --identity"))
    unconfirmed = proposed_elements(d.model_dump(mode="json", by_alias=True, exclude_none=True))
    if unconfirmed:                    # agents propose; only what a person confirmed is enforced (ADR-0041)
        problems.append(fixed(f"the declaration has {len(unconfirmed)} element(s) no person has confirmed "
                              f"({', '.join(unconfirmed[:5])}{', …' if len(unconfirmed) > 5 else ''})",
                              "a person confirms them (set `status: confirmed`, or confirm through the authoring "
                              "loop) before the proxy enforces them"))
    for an, a in d.actions.items():
        for e in a.effects:
            if e.call and e.call.startswith(UPSTREAM) and e.call not in UPSTREAM_SERVICES:
                problems.append(fixed(f"action {an} calls {e.call}, which the binding does not bind",
                                      f"bind {e.call[len(UPSTREAM):]} to {an} in the binding, or remove the call"))
    for name, tb in binding.tools.items():
        if tb.read:
            continue
        a = d.actions.get(tb.action)
        if a is None:
            problems.append(fixed(f"tool {name} is bound to {tb.action}, which the declaration does not have",
                                  f"use one of {', '.join(sorted(d.actions))}"))
            continue
        if not any(e.call == f"{UPSTREAM}{name}" for e in a.effects):
            problems.append(fixed(f"action {tb.action} does not call {UPSTREAM}{name}",
                                  f"add the effect `call: {UPSTREAM}{name}` with its inputs and a `reply` action"))
        if tb.load and tb.new_id:
            problems.append(fixed(f"tool {name} creates an object, so there is nothing to load",
                                  "drop `load:` from a creating tool"))
        if tb.load and not (tb.load in binding.tools and binding.tools[tb.load].read):
            problems.append(fixed(f"tool {name} loads objects with {tb.load}, which the binding does not mark "
                                  "`read: true`", f"bind {tb.load} as a read-only tool, or drop `load:`"))
        if bool(a.creates) != bool(tb.new_id):
            problems.append(fixed(f"tool {name}: action {tb.action} {'creates' if a.creates else 'targets'} an object",
                                  f"name its argument with `{'new_id' if a.creates else 'target'}:`"))
    for name, tb in binding.tools.items():
        if tb.batch and (tb.read or binding.screen):
            problems.append(fixed(f"tool {name} has `batch: true`, but " + (
                                  "it only reads" if tb.read else "each call that works a screen takes long, and is looked at by itself"),
                                  "leave `batch` out"))
        if tb.read_back:
            rb = tb.read_back["tool"]
            if not (rb in binding.tools and binding.tools[rb].read):
                problems.append(fixed(f"tool {name} reads back with {rb}, which the binding does not mark `read: true`",
                                      f"bind {rb} as a read-only tool"))
            try:
                from ..expr import parse
                from ..expr.ast import Call
                from ..expr.text import nodes
                tree = parse(tb.read_back["done"])
                if any(isinstance(n, Call) and n.name == "sum" for n in nodes(tree)):
                    problems.append(fixed(f"tool {name}: read_back `done` uses sum(), which is for a domain's rules",
                                          "compare the fields the read tool returns with `params`"))
                reads = paths_read(tree)
                roots = {"answer", "params", *(["before"] if binding.screen else [])}
                if (other := sorted({p.root for p in reads} - roots)):
                    problems.append(fixed(f"tool {name}: read_back `done` reads {', '.join(other)}",
                                          f"compare only {', '.join(sorted(roots))}"
                                          + ("" if binding.screen else " (`before` is for `screen: true`)")))
                elif binding.screen and not any(p.root == "answer" for p in reads):
                    problems.append(fixed(f"tool {name}: read_back `done` reads nothing from `answer`",
                                          "compare a field the read tool returns with `params`"))
            except Exception as e:                                   # noqa: BLE001
                problems.append(fixed(f"tool {name}: read_back `done` does not parse ({e})",
                                      "write a check over `answer` (the read tool's answer) and `params` (the call's)"))
            if not binding.screen and "unchanged" in tb.read_back:
                problems.append(fixed(f"tool {name}: read_back has unchanged, which only a screen uses",
                                      "set `upstream.screen: true` if the server works a screen, or remove it"))
            if not binding.screen and "settle_after" in tb.read_back and (tb.new_id or tb.load != rb):
                problems.append(fixed(f"tool {name}: read_back has settle_after, but the object is not read before the call, so "
                                      "nothing can show that the call did not happen",
                                      "leave settle_after out: a tool that creates an object has nothing to read before" if tb.new_id
                                      else f"add `load: {rb}`, or leave settle_after out"))
    if binding.screen:
        problems += _screen_problems(d, binding)
    for action in sorted(n for n, a in d.actions.items() if any((e.call or "").startswith(UPSTREAM) for e in a.effects)):
        for s in sums_deciding(d, action):
            if s.link and d.links[s.link].cardinality.endswith("-to-many") and binding.sync.get(s.item, {}).get("before_sums"):
                problems.append(fixed(f"{s.where} adds up the {s.item} objects by their link {s.link}, which names many, and `before_sums` cannot "
                                      "tell from a list whether it names them all",
                                      f"add them up by a link to one, or leave `before_sums` out of the `sync` of {s.item}"))
    for obj, spec in binding.sync.items():
        if obj not in d.objects:
            problems.append(fixed(f"sync names {obj}, which the declaration does not have",
                                  f"use one of {', '.join(sorted(d.objects))}"))
        if spec["list"] not in binding.tools and spec.get("query"):
            continue                       # only the question is offered; `register` asks the server whether it reads
        if not (spec["list"] in binding.tools and binding.tools[spec["list"]].read):
            problems.append(fixed(f"sync lists {obj} with {spec['list']}, which the binding does not mark `read: true`",
                                  f"bind {spec['list']} as a read-only tool"))
    return problems


def _screen_problems(d: Any, binding: Binding) -> list[str]:
    """What a screen's binding, and any action that calls it, may not do (ADR-0074 §3): only a
    read-back can settle its calls, so nothing may be recorded as done before one."""
    from ..expr import parse
    problems = []
    for tb in binding.tools.values():
        a = None if tb.read else d.actions.get(tb.action)
        if tb.read:
            continue
        if tb.new_id or (a is not None and a.creates):
            problems.append(fixed(f"tool {tb.name} creates an object through a screen, where there is nothing to read before it",
                                  "create it in the system itself, or through its API or file import"))
        elif lacks := [k for k in ("load", "read_back") if not getattr(tb, k)]:
            problems.append(fixed(f"tool {tb.name} works a screen and has no {' or '.join(f'`{k}`' for k in lacks)}",
                                  "name the read tool that shows the object before the call (`load`) and after it "
                                  "(`read_back`)"))

    def reads(expr: Any) -> set[str]:
        try:
            return {p.dotted() for p in paths_read(parse(expr))} if isinstance(expr, str) else set()
        except Exception:                                         # noqa: BLE001 - `validate_domain` names it
            return set()

    def needs_ok(check: str) -> bool:                             # false when the call did not happen, whatever else holds
        try:
            return decide_done(parse(check), {"params": {"ok": False}}) is False
        except Exception:                                         # noqa: BLE001 - it asks about more than `ok`
            return False
    calling = {an: calls for an, a in d.actions.items()
               if (calls := {e.reply for e in a.effects if (e.call or "").startswith(UPSTREAM)})}
    replies = set().union(*calling.values())
    bound = {tb.action for tb in binding.tools.values() if not tb.read}
    for an, calls in calling.items():                             # a timer's and a reaction's calls too
        a = d.actions[an]
        if a.creates and an not in bound:
            problems.append(fixed(f"action {an} creates an object and calls a screen, where there is nothing to read before it",
                                  "create it in the system itself, or through its API or file import"))
        if a.creates or (an in replies and an not in bound and {getattr(r, "role", r) for r in a.actor} == {"external:kernel"}):
            continue                                              # a reply records its own call, confirmed, and may call next
        if any(e.call is None for e in a.effects):
            problems.append(fixed(f"action {an} sets a fact itself beside its call to a screen, before anything is read back",
                                  "let the reply action set it"))
        for hn, h in d.handoffs.items():
            if h.when.action == an:
                problems.append(fixed(f"handoff {hn} leaves when {an} is taken, before anything is read back",
                                      f"send it when the reply ({', '.join(sorted(calls))}) is taken"))
        tr = d.transitions.get(a.object_type)
        for stage, row in (tr.matrix if tr else {}).items():
            for to in _goes_to(row.get(an)) - {stage}:
                if not any(_goes_to(tr.matrix.get(to, {}).get(r)) - {to} for r in calls):
                    problems.append(fixed(f"action {an} moves {stage} to {to} before anything is read back, and its reply "
                                          "does not move it on", f"keep the stage in {an}'s cell, and let the reply move "
                                          f"it to {to}"))
    for rn in sorted(replies & set(d.actions)):                   # a reply also runs for a call that did not happen
        r = d.actions[rn]
        tr = d.transitions.get(r.object_type)
        moves = any(_goes_to(row.get(rn)) - {stage} for stage, row in (tr.matrix if tr else {}).items())
        sets = [v for e in r.effects for v in (e.set or {}).values()]
        blind = [v for v in sets if not reads(v) & {"params.ok", "params.error"}]
        if "ok" in r.params and (moves or blind) and not any(needs_ok(c.check) for c in r.preconditions):
            problems.append(fixed(f"the reply {rn} records the change even when the call did not happen (`ok: false`)",
                                  f"add a precondition to {rn} with the check `params.ok == true`"))
    return problems


def _goes_to(cell: Any) -> set[str]:
    """The stages a transition cell can lead to."""
    if isinstance(cell, str):
        return set() if cell in ("n/a", "undecided") else {cell}
    if (to := getattr(cell, "to", None)) is not None:
        return {to}
    return {x for x in (getattr(cell, "by_role", None) or {}).values() if isinstance(x, str) and x != "n/a"}


# -- what the server says (ADR-0052 §4, ADR-0062 §1) ------------------------------------------------
DRIFT = "drift:"


def names_link(ex: Any, obj_type: str, k: str, v: Any) -> bool:
    """Whether the server's field `k` says which object the link `k` names: the id of one recorded here as its
    type, or null where the link may be empty. A name or a number that is no such id says nothing, and neither
    does a list for a link to many: it may hold a part (ADR-0077 §3)."""
    link = ex.d.links.get(k)
    if link is None or link.from_ != obj_type or link.cardinality.endswith("-to-many"):
        return False
    if v is None:
        return not link.required
    found = ex.lookup(str(v)) if isinstance(v, (str, int)) and not isinstance(v, bool) and v != "" else None
    return found is not None and found[0] == link.to


def _adds(ex: Any, sums: list[Any], link: str, target: str, named: Any) -> bool:
    """Whether a sum over the referrers by `link` may be over those of `named`: yes when it cannot be told."""
    from ..expr import EvalError, evaluate
    from ..semantics.interpreter import ObjectView
    found = ex.lookup(target)
    for s in [s for s in sums if s.link == link]:
        try:
            of = ObjectView(ex.d, found[0], found[1], ex.lookup)
            if len(s.over.args) == 2:
                of = evaluate(s.over.args[1], ex._model.interp._env(of, None, {}))
            if of["id"] == str(named):
                return True
        except (EvalError, KeyError, TypeError):
            return True
    return False


def record_from_server(ex: Any, obj_type: str, oid: str, raw: dict[str, Any], source: str,
                       text_numbers: bool = False) -> dict[str, Any]:
    """Record one object as the server describes it. A new object is recorded as the server's (a
    system fixture). For one the gate has, the facts that changed are recorded as read from the
    server. The stage stays the gate's: a different stage on the server is drift, recorded in
    `drift:<id>`. A field named as a link of the object to one other, with the id of one recorded here, is
    recorded as that link; anything else there leaves the link as it was, and is named in `left` (ADR-0077 §3). While a call on the object is open its stage is not compared: the call may be
    why it differs (ADR-0074 §2). Returns {result: loaded | refreshed | unchanged, changed, drift, left}.
    Raises ValueError, with its fix, when the server's description cannot be checked."""
    from ..semantics.model import SYSTEM
    from ..semantics.types import Event
    obj = ex.d.objects[obj_type]
    field_ = ex.d.transitions[obj_type].field if obj_type in ex.d.transitions else None
    data = {k: typed(v, obj.properties[k].type) if text_numbers else v
            for k, v in raw.items() if k in obj.properties}
    linked = {k: v for k, v in raw.items() if k in ex.d.links and ex.d.links[k].from_ == obj_type and k not in obj.properties}
    data |= {k: None if v is None else str(v) for k, v in linked.items() if names_link(ex, obj_type, k, v)}
    left = sorted(k for k in linked if k not in data)
    found = ex.lookup(oid)
    have = found[1] if found else {}
    new = {k: v for k, v in data.items() if not (k == field_ and found)}   # the stage is the gate's
    merged = {**have, **new}
    missing = [k for k, sp in obj.properties.items() if not sp.optional and merged.get(k) is None]
    bad = [k for k, v in new.items() if k in obj.properties and v is not None and not _fits(obj.properties[k], v)]
    if missing or bad:
        raise ValueError(fixed(f"{oid} from {source} cannot be checked: " + "; ".join(
            [*(f"no {k}" for k in missing), *(f"{k}={new[k]!r} is not a valid {obj.properties[k].type or 'value'}"
                                              + (f" (one of {obj.properties[k].enum})" if obj.properties[k].enum else "")
                                              for k in bad)]),
            f"make {source} return {', '.join(sorted(k for k, sp in obj.properties.items() if not sp.optional))} "
            "with their declared types; nothing was sent"))
    if not found:
        ex.seed(obj_type, {"id": oid, **new})
        return {"result": "loaded", "changed": sorted(new), "drift": None, "left": left}
    changed = {k: v for k, v in new.items() if have.get(k) != v}
    if changed:
        ex.store.append(oid, ex.store.version(oid), [Event(
            f"{obj_type}ReadFromServer", oid, obj_type, at=datetime.now(UTC), actor=SYSTEM.ref(),
            payload={"changes": changed, "params": {}, "action": None, "source": source},
            domain_version=ex.d.version)])
    drift = None
    if field_ and field_ in data and data[field_] != have.get(field_) and not unknown_effects(ex, oid):
        drift = {"gate": have.get(field_), "server": data[field_]}
        evs = ex.store.read(DRIFT + oid)
        last = evs[-1] if evs else None
        same = last is not None and (last.payload.get("gate"), last.payload.get("server")) == (drift["gate"], drift["server"])
        if last is not None and last.type == "DriftResolved" and same:
            drift = None                       # a person kept the gate's stage against this very difference
        elif not (last is not None and last.type == "DriftObserved" and same):
            _drift_event(ex, oid, obj_type, "DriftObserved", {**drift, "field": field_, "source": source})
    return {"result": "refreshed" if changed else "unchanged", "changed": sorted(changed), "drift": drift, "left": left}


def _fits(spec: Any, v: Any) -> bool:
    if spec.enum:
        return v in spec.enum
    ok = {"string": isinstance(v, str), "datetime": isinstance(v, str), "boolean": isinstance(v, bool),
          "integer": isinstance(v, int) and not isinstance(v, bool),
          "number": isinstance(v, (int, float)) and not isinstance(v, bool)}.get(spec.type, False)
    return ok and (spec.min is None or v >= spec.min) and (spec.max is None or v <= spec.max)


def _drift_event(ex: Any, oid: str, obj_type: str, etype: str, payload: dict[str, Any], actor: Any = None) -> None:
    from ..semantics.model import SYSTEM
    from ..semantics.types import Event
    stream = DRIFT + oid
    if etype == "DriftObserved":           # work done around the gate (ADR-0063 §1); the type stays local
        from ..gaps import record
        record("around-gate", "proxy:drift", obj_type)
    ex.store.append(stream, ex.store.version(stream), [Event(
        etype, stream, "Drift", at=datetime.now(UTC), actor=(actor or SYSTEM).ref(), kind="drift",
        payload={"object": oid, "type": obj_type, **payload}, domain_version=ex.d.version)])


def drift_of(ex: Any, oid: str) -> dict[str, Any] | None:
    """The object's unresolved drift: {gate, server, field} from its last `DriftObserved`, or None."""
    evs = ex.store.read(DRIFT + oid)
    if not evs or evs[-1].type != "DriftObserved":
        return None
    return dict(evs[-1].payload)


def cautions(d: Any, binding: Binding) -> list[str]:
    """What a person should know of the rules that add up other objects (ADR-0077 §3). Nothing here stops the proxy."""
    out: list[str] = []
    for action, a in sorted(d.actions.items()):
        calls = any((e.call or "").startswith(UPSTREAM) for e in a.effects)
        if not calls and all(r.startswith("external:") or r == "system" for r in (getattr(r, "role", r) for r in a.actor)):
            continue                       # it records what the server answered
        for s in sums_deciding(d, action):
            if not calls and s.where.startswith("invariants."):
                continue
            for t in s.types:
                if calls and binding.sync.get(t, {}).get("before_sums"):
                    continue
                out.append(fixed(f"{s.where} adds up what was last recorded here of each {t}, so a change made outside the gate is not in it",
                                 f"set `before_sums: true` in the binding's `sync` of {t}, or run `toprope-proxy --sync` often" if calls else
                                 f"run `toprope-proxy --sync` often: {action} calls no tool of the server, so nothing is read before it"))
            if s.link is None:
                owner = d.links[s.over.attrs[-1]].from_
                back = sorted(k for k, l in d.links.items() if l.from_ == s.item and l.to == owner and not l.cardinality.endswith("-to-many"))
                of = ".".join((s.over.root, *s.over.attrs[:-1]))
                out.append(fixed(f"{s.where} adds up the list {s.over.dotted()}, which holds a new {s.item} only once something records it there",
                                 f"write `referrers('{back[0]}', {of})` instead" if back else
                                 f"declare a link from {s.item} to {owner}, and write `referrers('LINK', {of})` instead"))
    return list(dict.fromkeys(out))


def _text_numbers(binding: Binding, name: str) -> bool:
    """Whether what the list tool `name` answers has numbers written as text."""
    return any(t.text_numbers for n, t in binding.tools.items() if n == name or t.load == name)


def sync(ex: Any, binding: Binding, upstream: Upstream) -> dict[str, Any]:
    """Read every object the binding's list tools name (ADR-0062 §1): new ones are recorded as the
    server's, changed facts as read from it, a different stage as drift, and objects the server no
    longer lists as missing (recorded, not removed). `held` lists the objects with a call that is not
    settled: their stage is not compared, and if the server did not answer, nothing the list says of them is recorded, since it may be
    from before that call (ADR-0074 §2, ADR-0077 §3). `unsteady`, when there, names the types whose list moved
    during both readings: one may have been missed, so none is called missing (ADR-0076 §1)."""
    report: dict[str, Any] = {"loaded": [], "refreshed": [], "drift": [], "held": [], "missing": [], "unreadable": []}
    again = []                                       # rows with a link to an object that was not recorded yet
    for obj_type, spec in sorted(binding.sync.items()):
        known = [oid for oid, _ in ex._model.scan(obj_type)]
        listed, unsteady = read_known(upstream, obj_type, spec, known)       # before anything is recorded
        if unsteady:
            report["unsteady"] = [*report.get("unsteady", []), obj_type]
        text = _text_numbers(binding, spec["list"])
        report["unreadable"] += [{"type": obj_type, "item": item, "why": f"no `{spec['id']}`"} for item in listed.bare]
        for oid, item in listed.rows.items():
            if oid in known and ex.unanswered(oid):         # the row may be from before that call
                report["held"].append(oid)
                continue
            try:
                r = record_from_server(ex, obj_type, oid, item, spec["list"], text)
            except ValueError as e:
                report["unreadable"].append({"type": obj_type, "id": oid, "why": str(e)})
                continue
            if r["result"] in ("loaded", "refreshed"):
                report[r["result"]].append(oid)
            if r["left"]:
                again.append((obj_type, oid, item, spec["list"], text))
            if r["drift"]:
                report["drift"].append({"id": oid, **r["drift"]})
            if unknown_effects(ex, oid):
                report["held"].append(oid)
        for oid in [k for k in known if k not in listed.rows and not unsteady]:
            report["missing"].append(oid)
            evs = ex.store.read(DRIFT + oid)
            if not evs or evs[-1].type != "MissingOnServer":
                _drift_event(ex, oid, obj_type, "MissingOnServer", {"source": spec["list"]})
    for obj_type, oid, item, name, text in again:
        r = record_from_server(ex, obj_type, oid, item, name, text)
        if r["result"] == "refreshed" and oid not in report["loaded"] and oid not in report["refreshed"]:
            report["refreshed"].append(oid)
    return report


def resolve_drift(ex: Any, oid: str, keep: str, caller: Any) -> dict[str, Any]:
    """A person decides an object's drift (ADR-0062 §1): `server` takes the server's stage as the
    gate's; `gate` keeps the gate's. Either way it is recorded with who decided."""
    from ..semantics.types import Event
    if caller is None or caller.actor.kind != "person":
        raise PermissionError(fixed("only a person resolves drift (ADR-0062 §1)",
                                    "ask the person the agent acts for to resolve it"))
    _hold(ex, oid)
    d = drift_of(ex, oid)
    if d is None:
        raise LookupError(fixed(f"{oid} has no unresolved drift", "run `toprope-proxy --sync` to see what drifted"))
    if keep not in ("gate", "server"):
        raise ValueError(fixed(f"--keep {keep!r}", "keep `gate` (the gate's stage) or `server` (the server's)"))
    if keep == "server":
        ex.store.append(oid, ex.store.version(oid), [Event(
            f"{d['type']}StageTakenFromServer", oid, d["type"], at=datetime.now(UTC), actor=caller.actor.ref(),
            payload={"changes": {d["field"]: d["server"]}, "params": {}, "action": None, "drift": True},
            domain_version=ex.d.version)])
    _drift_event(ex, oid, d["type"], "DriftResolved", {"keep": keep, "gate": d["gate"], "server": d["server"]},
                 caller.actor)
    return {"id": oid, "keep": keep, "stage": d["server"] if keep == "server" else d["gate"]}


def offered_to_agents(d: Any, tb: ToolBinding) -> bool:
    """Whether the agent is offered a bound tool. A tool bound to an action only `system` takes is
    not: no agent could take it, and the proxy's own tick calls it (ADR-0062 §4)."""
    a = None if tb.read else d.actions.get(tb.action)
    return a is None or {getattr(r, "role", r) for r in a.actor} != {"system"}


def audit_line(audit: str | Path | None, entry: dict[str, Any]) -> None:
    if audit:
        with open(audit, "a") as f:
            f.write(json.dumps({"at": datetime.now(UTC).isoformat(), **entry}, default=str) + "\n")


class Ticker:
    """`toprope-proxy --tick-every SECONDS` (ADR-0062 §4): `Execution.tick()` in the proxy
    process, so a timer's action can call the upstream tools only this process reaches. Each tick
    holds the gate's lock, as a gated call does, and is written to the audit log. It ticks once at
    start, then every `every` seconds, until stopped."""

    def __init__(self, ex: Any, every: float, *, lock: Any = None, audit: str | Path | None = None):
        if not every > 0:
            raise ValueError(fixed(f"--tick-every must be a number of seconds above 0, not {every}",
                                   "give how often to tick, e.g. `--tick-every 300`"))
        self.ex, self.every, self.audit = ex, float(every), audit
        self.lock = lock or threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def once(self) -> list[dict[str, Any]]:
        with one_call(self.ex, self.lock) as ex:
            again = (ex.look_again(None) if ex.look_again is not None else None) or {}
            report = ex.tick()
            last = getattr(ex.services, "last", None)
            if isinstance(last, dict):
                last.clear()                  # answers no agent waits for: a gated call takes its own under the lock
        for r in [*again.get("happened", []), *again.get("did_not_happen", [])]:
            audit_line(self.audit, {"read_back": r["effect"], "object": r["object"], "happened": r["happened"]})
        for r in report:
            audit_line(self.audit, {"tick": r["timer"], **({"reaction": r["reaction"]} if "reaction" in r else {}), "caller": "system", "action": r["action"],
                                    "object": r["object"], "status": r["status"], "code": r["code"]})
        return report

    def _loop(self) -> None:
        while True:
            try:
                self.once()
            except Exception as e:                       # noqa: BLE001 - the next tick tries again
                audit_line(self.audit, {"tick": None, "error": f"{type(e).__name__}: {e}"})
            if self._stop.wait(self.every):
                return

    def start(self) -> Ticker:
        self._thread = threading.Thread(target=self._loop, name="toprope-proxy-tick", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=60)


def guard(ex: Any, binding: Binding, upstream: Upstream, audit: str | Path | None = None) -> None:
    """Make every upstream call `ex` sends read its object from the server first, and stop at
    drift, whoever starts it: an agent, a timer, a reaction or an operation (ADR-0074 §2). `ex`
    itself refuses a call on an object with an open one, before this reads anything."""
    if isinstance(ex.services, UpstreamServices):
        ex.services.text_numbers = {n for n, tb in binding.tools.items() if tb.text_numbers}
        ex.services.screen = binding.screen
        ex.services.run_id = None

    def for_call(gate: Gate) -> Any:
        one, away = ex.beside(gate), _Away(upstream, gate)
        if isinstance(ex.services, UpstreamServices):
            one.services = copy.copy(ex.services)
            one.services.upstream, one.services.last = away, {}
        guard(one, binding, away, audit)
        return one

    def before(action: str, target: str, actor: Any) -> Outcome | None:
        ex.readings, ex.unread = {}, None
        a = ex.d.actions[action]
        tools = [e.call[len(UPSTREAM):] for e in a.effects if (e.call or "").startswith(UPSTREAM)]
        read = set()
        for name in tools:
            tb = binding.tools.get(name)
            if tb is None or not tb.load or tb.load in read:
                continue
            read.add(tb.load)
            why = load(name, tb, a.object_type, target, actor.id)
            if why is not None:
                ex.unread = why[0]
                return Outcome("rejected", "unreadable", why[1], held=True)
        if tools and (out := read_summed(action, target, actor.id)) is not None:
            return out
        if (dr := drift_of(ex, target)) is not None:               # the gate's stage may no longer be true
            return Outcome("denied", "drift", fixed(
                f"Refused: {target} drifted, its stage is {dr['gate']!r} here and {dr['server']!r} on the server",
                f"a person decides with `toprope-proxy --resolve-drift {target} --keep gate|server`"), held=True)
        return None

    def load(name: str, tb: ToolBinding, obj_type: str, target: str, who: str) -> tuple[str, str] | None:
        """Read the object, so the gate decides on what the server says now (`record_from_server`). Returns
        why it could not: `unreachable` (no answer), `changing`, or `unreadable` (asking again does not help)."""
        try:
            for _ in range(3):
                seen = ex.store.version(target)
                res = upstream.call(tb.load, {} if tb.target_value else {tb.target: target})
                if ex.store.version(target) == seen:
                    break                     # else a timer or a reaction moved it meanwhile: this may be older than that
            else:
                return "changing", fixed(f"{name}: {target} kept changing here while {tb.load} read it",
                                         "ask again in a moment; nothing was sent")
        except Exception as e:                                    # noqa: BLE001 - no answer: refuse, fail closed
            return "unreachable", fixed(f"{name}: could not read {target} with {tb.load} ({type(e).__name__}: {e})",
                                        "ask again when the server answers; nothing was sent")
        if getattr(res, "is_error", False):
            return "unreadable", fixed(f"{name}: {tb.load} could not read {target}: {answer(res).get('result')}",
                                       f"check that {target} exists on the server; nothing was sent")
        ex.readings[(target, tb.load)] = res
        try:
            if binding.screen and not tb.target_value:
                _is_page_of(binding, obj_type, target, answer(res), tb.load)
            r = record_from_server(ex, obj_type, target, answer(res), tb.load, tb.text_numbers)
        except ValueError as e:
            return "unreadable", str(e)
        if r["result"] == "loaded":
            audit_line(audit, {"tool": tb.load, "caller": who, "loaded": target, "for": name})
        elif r["result"] == "refreshed":
            audit_line(audit, {"tool": tb.load, "caller": who, "refreshed": target, "changed": r["changed"], "for": name})
        if r["drift"]:
            field_ = ex.d.transitions[obj_type].field
            audit_line(audit, {"tool": tb.load, "caller": who, "drift": target, field_: r["drift"]})
        return None

    def read_summed(action: str, target: str, who: str) -> Outcome | None:
        """Read the whole list of each type the action's rules add up, where the binding asks for it (`before_sums`,
        ADR-0077 §3), and record it. Returns why the call may not be made on it. What is
        wrong with a row goes to the audit log, not to the caller, who may not see that object (ADR-0073)."""
        def note(kind: str, detail: str | None = None) -> None:
            ex.unread = kind
            if detail is not None:
                audit_line(audit, {"tool": name, "caller": who, "for": action, "unreadable": detail})
        sums = sums_deciding(ex.d, action)
        owners = {ex.d.links[s.link].to for s in sums if s.link}          # first: a row may name one that is new
        wanted = {t for s in sums for t in s.types} | owners
        for obj_type in sorted((t for t in wanted if binding.sync.get(t, {}).get("before_sums")), key=lambda t: (t not in owners, t)):
            spec, links = binding.sync[obj_type], sorted({s.link for s in sums if s.item == obj_type and s.link})
            name, text = spec["list"], _text_numbers(binding, spec["list"])
            for _ in range(3):
                seen = {oid: ex.store.version(oid) for oid, _ in ex._model.scan(obj_type)}
                try:
                    listed, _grew = read_whole(upstream, obj_type, spec)
                except ListError as e:
                    note("unreachable", str(e))
                    return Outcome("rejected", "unreadable", fixed(f"{action} adds up every {obj_type}, and {name} could not be read whole; nothing was sent",
                              "ask again in a moment; if it stays, `toprope-proxy --sync` and the audit log say why"), held=True)
                rows = {str(row[spec["id"]]): row for row in listed}
                facts = dict(rows)
                for (oid, _tool), res in ex.readings.items():          # just read by itself: the list only adds what that left out
                    if oid in rows and obj_type == ex.d.actions[action].object_type:
                        said = answer(res)
                        facts[oid] = {k: v for k, v in rows[oid].items() if k not in said
                                      or k in ex.d.links and not names_link(ex, obj_type, k, said[k])}
                moved, open_, got = False, [], {"loaded": [], "refreshed": [], "drift": []}
                again = []
                for oid, row in facts.items():
                    if oid in seen and ex.unanswered(oid):              # the row may be from before that call
                        open_.append(oid)
                        continue
                    if ex.store.version(oid) != seen.get(oid, 0):      # it changed here meanwhile: the row may be older
                        moved = True
                        continue
                    try:
                        r = record_from_server(ex, obj_type, oid, row, name, text)
                    except ValueError as e:
                        note("unreadable", str(e))
                        return Outcome("rejected", "unreadable", fixed(f"a {obj_type} from {name} cannot be checked, and {action} adds up every one; nothing was sent",
                                  f"see which and why with `toprope-proxy --sync` or in the audit log, and correct it on the server or in {name}"), held=True)
                    if r["left"]:
                        again.append(oid)
                    if r["result"] in got:
                        got[r["result"]].append(oid)
                    if r["drift"]:
                        got["drift"].append(oid)
                for oid in again:                                      # one it names may have come after it
                    record_from_server(ex, obj_type, oid, facts[oid], name, text)
                if any(got.values()):
                    audit_line(audit, {"tool": name, "caller": who, "for": action, **{k: v for k, v in got.items() if v}})
                for oid, row in rows.items():
                    if lost := [k for k in links if k not in row or not names_link(ex, obj_type, k, row[k])]:
                        to = ex.d.links[lost[0]].to
                        note("unreadable", f"{oid}: {lost[0]}={row.get(lost[0])!r}")
                        return Outcome("rejected", "unreadable", fixed(f"{name} does not say which {to} recorded here a {obj_type} belongs to, so what {action} "
                                  "adds up may miss it; nothing was sent",
                                  f"make {name} return `{lost[0]}`, the id of the {to}, for every {obj_type}; if it does, record every {to} "
                                  f"too, with `sync` of {to} and `toprope-proxy --sync`"), held=True)
                for oid in open_:
                    # the gate's record holds what the call was to do: the total counts it there, and the check for unsettled calls
                    # sees it. One that the server still has elsewhere is in a total that does not count it here
                    have = ex.lookup(oid)[1]
                    if any(have.get(k) != rows[oid][k] and _adds(ex, sums, k, target, rows[oid][k]) for k in links):
                        return ex.another_unsettled(action)
                if not moved:
                    break
            else:
                note("changing")
                return Outcome("rejected", "unreadable", fixed(f"{obj_type} objects kept changing here while {name} read them", "ask again in a moment; nothing was sent"), held=True)
        return None

    def summed_drift(cmd: Any) -> Outcome | None:
        """A sum that reads a stage may not trust an object whose stage differs on the server."""
        staged = {s.item for s in sums_deciding(ex.d, cmd.action)
                  if s.item in ex.d.transitions and (s.reads is None or (s.item, ex.d.transitions[s.item].field) in s.reads)}
        if not staged:
            return None
        _, reads = ex._model.preview(cmd)
        for kind, oid in sorted(reads):
            if kind == "object" and oid != cmd.target and drift_of(ex, oid) is not None and ex.lookup(oid)[0] in staged:
                return Outcome("denied", "drift", fixed(       # which one is not said: the caller may not see it (ADR-0073)
                    f"Refused: a rule of {cmd.action} adds up objects by their stage, and one has another stage on the server",
                    "a person finds it with `toprope-proxy --sync` and decides with `--resolve-drift <id> --keep gate|server`"), held=True)
        return None

    def before_send(p: Any, read: dict[tuple[str, str], Any]) -> tuple[Any, str | None]:
        """Raises NotSent when the object could not be read: the call waits, and is tried again.
        Returns what to keep with the call: `before`, the fields a read-back will look at as they are now, and
        the names of all the fields it `shows`. For a screen, also why the call
        may not be sent: a read-back could not tell what it did (ADR-0074 §3)."""
        name, oid = p.event.payload["service"][len(UPSTREAM):], p.event.stream
        tb = binding.tools.get(name)
        if tb is None or not tb.read_back:
            return None, None
        rb = tb.read_back["tool"]
        try:
            res = read.get((oid, rb))
            if res is None and binding.screen:
                res = upstream.call(rb, {} if tb.target_value else {tb.target: oid})
            if res is None:
                return None, None
            ans = _reading(ex, binding, tb, oid, res)
            check_ = _done(tb)
        except Exception as e:                                    # noqa: BLE001
            if not binding.screen:
                return None, None
            raise NotSent(f"{oid} could not be read with {rb} ({type(e).__name__}: {e})") from e
        looked_at = [p for p in paths_read(check_) if p.root in ("answer", "before")]
        fields = {*(p.attrs[0] for p in looked_at if p.attrs), *tb.read_back.get("unchanged", [])}
        kept = ans if any(not p.attrs for p in looked_at) else {k: ans[k] for k in sorted(fields) if k in ans}
        kept = {"before": kept, "shows": sorted(ans)}
        if not binding.screen:
            return kept, None
        if gone := [k for k in tb.read_back.get("unchanged", []) if k not in ans]:
            return kept, fixed(f"{rb} does not show {', '.join(gone)}, which must stay unchanged; nothing was sent",
                               f"make {rb} return it, or take it out of `unchanged`")
        already = decide_done(check_, {"answer": ans, "params": p.event.payload.get("inputs") or {}, "before": ans},
                              tb.text_numbers or binding.tools[rb].text_numbers)
        if already is True:
            return kept, fixed(f"the system already showed this for {oid} when it was asked; nothing was sent",
                               "there was nothing to change")
        if already is not False:
            kept["cannot_tell"] = already                         # it names values: not for the agent (ADR-0073)
            return kept, fixed("`done` cannot be decided on the page as it is before the call, so a read-back could not show "
                               "what the call did; nothing was sent", "say in `done` what a missing value means, e.g. `exists(answer.x) and …`")
        if binding.run_status and isinstance(ex.services, UpstreamServices):
            # another store in front of the same executor may have an effect of the same name
            kept["run"] = ex.services.run_id = f"{p.id}#{uuid.uuid4().hex[:12]}"
        return kept, None

    def read_back(box: Any, p: Any) -> None:
        def look() -> str:
            """Why it is still open, or nothing."""
            try:
                r = _find_out(ex, binding, server(), p.id, box.resolution(p.id, "effect"), box, by_itself=True)
            except Exception as e:                                # noqa: BLE001 - it stays unknown, and is read again
                return f"{type(e).__name__}: {e}"
            if isinstance(r, str):
                return r
            ex.looked = [*ex.looked, r]
            audit_line(audit, {"read_back": p.id, "object": p.event.stream, "happened": r["happened"]})
            return ""
        if binding.screen:
            if box.resolution(p.id, "effect").payload.get("code") == "unconfirmed":      # else its run may still be going
                look()
            return
        tb = binding.tools.get(p.event.payload["service"][len(UPSTREAM):])
        if tb is None or not tb.read_back or not (why := look()) or why.startswith("TimeoutError"):   # it hangs
            return
        wait = duration(tb.read_back.get("settle_after"))
        if wait is not None and wait <= PATIENCE and box.resolution(p.id, "effect").payload.get("code") == "unknown":
            with ex.gate.away() if ex.gate is not None else nullcontext():
                time.sleep(wait)
            look()

    def look_again(oid: str | None) -> dict[str, Any] | None:
        from ..handoff import open_effects, waiting_effects
        if not (oid is None or open_effects(ex.store, oid) or (binding.screen and waiting_effects(ex.store, oid))):
            return None
        r = resolve_unknown(ex, binding, server(), oid=oid, again=True)
        if oid is not None:                                       # a tick writes its own, and takes the held reactions
            settled = [*r["happened"], *r["did_not_happen"]]
            ex.looked = [*ex.looked, *settled]
            for s in settled:
                audit_line(audit, {"read_back": s["effect"], "object": s["object"], "happened": s["happened"]})
        return r

    def server() -> Any:
        return upstream if binding.screen else upstream.within(LOOK)    # an executor takes its time to read a page
    ex.before_call, ex.before_send, ex.read_back = before, before_send, read_back
    ex.after_read = summed_drift
    ex.for_call, ex.parallel = for_call, binding.parallel
    ex.look_again = look_again if any(tb.read_back for tb in binding.tools.values()) else None


def _done(tb: ToolBinding) -> Any:
    from ..expr import parse
    return parse(tb.read_back["done"])


def _as_declared(raw: dict[str, Any], kinds: dict[str, str | None], text: bool) -> dict[str, Any]:
    return {k: typed(v, kinds.get(k)) for k, v in raw.items()} if text else dict(raw)


def _is_page_of(binding: Binding, obj_type: str, oid: str, raw: dict[str, Any], tool: str) -> None:
    """Raises when what a screen's read tool answered names another object."""
    k = (binding.sync.get(obj_type) or {}).get("id", "id")
    if k in raw and str(raw[k]) != oid:
        raise ValueError(fixed(f"{tool} was asked for {oid} and answered about {raw[k]!r}",
                               f"make {tool} open the page of the object it is asked for, and return its id as `{k}` "
                               f"(or name the field in `sync: {{{obj_type}: {{id: ...}}}}`)"))


def _reading(ex: Any, binding: Binding, tb: ToolBinding, oid: str, res: Any) -> dict[str, Any]:
    """What a read-back tool answered about `oid`, with the declared types. Raises when it shows nothing."""
    rb = tb.read_back["tool"]
    if getattr(res, "is_error", False):
        raise RuntimeError(str(answer(res).get("result")))
    raw = answer(res)
    if set(raw) == {"result"} and isinstance(raw["result"], str) and "answer.result" not in {
            p.dotted() for p in paths_read(_done(tb))}:
        raise RuntimeError(fixed(f"{rb} answered with text, not an object: {raw['result'][:80]!r}",
                                 "run `--resolve` again once it answers, or let a person decide"))
    obj_type = ex.lookup(oid)[0]
    if binding.screen and not tb.target_value:                    # the gate's name for one object is its own
        _is_page_of(binding, obj_type, oid, raw, rb)
    props = ex.d.objects[obj_type].properties
    return _as_declared(raw, {**tb.result, **{k: sp.type for k, sp in props.items()}},
                        tb.text_numbers or binding.tools[rb].text_numbers)


def build_proxy(ex: Any, binding: Binding, upstream: Upstream, credentials: Any, *,
                audit: str | Path | None = None, lock: Any = None, **server_kwargs: Any) -> Any:
    """The MCP server an agent connects to. `ex` runs with `UpstreamServices` over `upstream`.
    `lock` keeps gated calls apart; give every proxy on one store the same one (`StoreLock`), or
    two of them can both see an object before either call has moved it."""
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.server.mcpserver.tools import Tool
    from mcp.types import ToolAnnotations
    from pydantic import Field, create_model

    from ..adapters.mcp import _RawArgs, _StrictArgs, describe_rules
    from ..handoff import EFFECT_PREFIX, OPEN, WAITING, effect_id

    class Told(ToolError):
        """What an agent is told of a gated call that is not done. `kind` is the list a request for many
        calls puts it in (ADR-0075 §3), with `why` in place of the whole text where that is enough. `stop`: whether the
        next call would wait for the same server in vain, so that such a request starts none (§4); None: if this
        one's answer was lost just now."""

        def __init__(self, kind: str, text: str, why: str | None = None, stop: bool | None = None):
            super().__init__(text)
            self.kind, self.why, self.stop = kind, why or text, stop

    many: list[Tool] = []                      # the `<tool>_batch` and `<list>_query` tools
    offered = upstream.tools()
    guard(ex, binding, upstream, audit)
    shared_ex, lock = ex, lock or threading.Lock()

    def log(entry: dict[str, Any]) -> None:
        audit_line(audit, entry)

    def make(name: str, tb: ToolBinding) -> Tool:
        up = offered[name]
        schema = json.loads(json.dumps(up.input_schema or {"type": "object", "properties": {}}))
        for arg in tb.hidden:
            schema.get("properties", {}).pop(arg, None)
        if RUN in tb.hidden and RUN in (schema.get("required") or []):
            schema["required"].remove(RUN)
        if not tb.read:
            schema.setdefault("properties", {})["idempotency_key"] = {
                "type": "string", "description": "Optional. The same key never runs the call twice; "
                                                 "without one, the same caller, tool and arguments count as one call."}

        def fn(**args: Any) -> dict[str, Any]:
            token = credentials()
            caller = shared_ex.identity.resolve(token)
            if caller is None:
                raise ToolError(fixed("Unknown or missing credentials", "connect with a token the proxy's identity knows"))
            if tb.read:
                log({"tool": name, "caller": caller.actor.id, "args": args, "gated": False})
                res = upstream.call(name, args)
                if res.is_error:
                    raise ToolError(str(answer(res).get("result")))
                return answer(res)
            ikey = args.pop("idempotency_key", None) or default_key(caller.actor.id, name, args)
            target = tb.target_value or args.get(tb.new_id or tb.target or "")
            if target is None:
                raise Told("refused", fixed(f"{name} needs `{tb.new_id or tb.target}`, the object it acts on",
                                      f"call it again with `{tb.new_id or tb.target}`"))
            action = shared_ex.d.actions[tb.action]
            params = {p: args[arg] for p in action.params
                      if (arg := tb.params.get(p, p)) in args and args[arg] is not None}
            with one_call(shared_ex, lock) as ex, _then_held(ex):
                if ex.look_again is not None:             # the server may show by now what an earlier call did
                    ex.look_again(str(target))
                    if not ex.store.claimed((caller.actor.id, tb.action, str(target), f"proxy:{ikey}")) and (
                            twin := _worked_unsaid(ex, caller.actor.id, tb.action, str(target), params)):
                        _say(ex, caller.actor.id, str(target), twin)
                        raise Told("refused", fixed(f"{name}: not sent. Your earlier call with the same arguments had got no answer; "
                                              f"reading {target} back showed that it worked ({twin})",
                                              "if that was this change, it is done; to make it once more, ask again"))
                out = ex.submit(token, tb.action, str(target), params, f"proxy:{ikey}")
                log({"tool": name, "caller": caller.actor.id, "args": args, "gated": True, "action": tb.action,
                     "status": out.status, "code": out.code})
                if out.code == "in-progress":
                    raise Told("unknown", fixed(f"{name}: the same call is still running", "ask again in a moment"))
                if out.code == "stopped":
                    raise Told("unknown", str(out.reason), stop=False)
                if out.held:                              # before any rule was asked
                    unread = getattr(ex, "unread", None) if out.code == "unreadable" else None
                    raise Told("refused" if out.code == "drift" or unread == "unreadable" else "not_tried", str(out.reason),
                               stop=unread == "unreachable")
                if not out.ok:
                    raise Told("refused", fixed(f"Refused by the declaration ({out.code}): {out.reason}",
                                                "if the declaration is wrong, a person changes it"),
                               str(out.reason).rsplit(" Fix: ", 1)[0])
                requested = [e for e in out.events if e.type == "EffectRequested"
                             and e.payload.get("service") == f"{UPSTREAM}{name}"]
                if not requested:
                    raise Told("failed", fixed(f"{name}: {tb.action} was recorded, but calls nothing upstream",
                                          "check the declaration's effect for this action"))
                res = ex.store.read(f"{EFFECT_PREFIX}{effect_id(requested[0])}")
                if not res:                       # the outbox raised before it could answer
                    ex._dispatch_events(list(out.events))
                    res = ex.store.read(f"{EFFECT_PREFIX}{effect_id(requested[0])}")
                raw = ex.services.last.pop(key(name, requested[0].payload.get("inputs") or {}), None)
                if res and res[-1].type == "EffectSucceeded" and res[-1].payload.get("read_back"):
                    _say(ex, caller.actor.id, str(target), effect_id(requested[0]))     # with this answer
            if res and res[-1].type == WAITING:
                if (w := res[-1].payload.get("for")) is None:
                    raise Told("unknown", fixed(f"{name} is not sent yet: {target} could not be read just before it "
                                          f"({effect_id(requested[0])})",
                                          "send the same call again, with the same key: it is sent once the read works. "
                                          "Or a person drops it with `toprope-proxy --resolve-unknown "
                                          f"{effect_id(requested[0])} --happened no`"))
                raise Told("unknown", fixed(f"{name} is not sent yet: it waits for {w}, which is not settled",
                                      "do not ask again with a new key: `toprope-proxy --resolve` settles that one and "
                                      "then sends this"))
            if not res:
                raise Told("not_tried", fixed(f"{name} was allowed but not sent", "ask again; nothing was sent upstream"))
            result = res[-1].payload.get("result") or {}
            eid = effect_id(requested[0])
            if binding.screen and res[-1].payload.get("code") == "unconfirmed" and res[-1].payload.get("ended"):
                raise Told("unknown", fixed(f"{name} is not confirmed yet: the run ended, and reading {target} back did not "
                                      f"confirm the change ({eid})",
                                      f"do not send it again: calls on {target} are held while it is read back, at the next "
                                      f"call on {target}, by `toprope-proxy --resolve` or its tick; if that never settles it, "
                                      f"a person decides with `--resolve-unknown {eid} --happened yes|no`"))
            if binding.screen:                            # what was read back or decided, not what the executor said
                raw = raw if isinstance(raw, Exception) else None
            if res[-1].payload.get("code") == "reply-refused":     # why is for `--resolve`: it may show hidden values (ADR-0073)
                raise Told("unknown", fixed(f"{name}: its outcome is known, but {requested[0].payload['reply']} was refused, so the "
                                      f"gate has not recorded it ({eid})",
                                      "do not send it again: `toprope-proxy --resolve` reads it back, or a person decides "
                                      f"with `--resolve-unknown {eid} --happened yes|no`; calls on {target} are held "
                                      "until then"))
            if res[-1].type in OPEN and binding.run_status:
                raise Told("unknown", fixed(f"{name}: the run did not say that it ended, so it may still be going ({eid})",
                                      "ask again later with the same key: whether the run ended is asked and "
                                      f"{target} is read back first, and nothing is sent twice. If that never settles it, a "
                                      f"person decides with `toprope-proxy --resolve-unknown {eid} --happened yes|no`"))
            if res[-1].type in OPEN:
                why = (f"{type(raw).__name__}: {raw}" if isinstance(raw, Exception) else
                       res[-1].payload.get("reason") or "the proxy stopped during the call")
                again = tb.read_back and any("before" in e.payload for e in res)     # else a look can settle nothing
                first = (f"ask again in a moment with the same key: {target} is read back first, and nothing is sent twice. "
                         "Or `toprope-proxy --resolve` reads it back, or a" if again else
                         "`toprope-proxy --resolve` reads it back, or a" if tb.read_back else "a")
                raise Told("unknown", fixed(f"{name}: the server did not answer ({why}); it may or may not have acted. "
                                      f"Recorded as unknown ({eid})",
                                      f"{first} person decides with `toprope-proxy --resolve-unknown {eid} --happened yes|no`; "
                                      f"calls on {target} are held until then"))
            if res[-1].type == "EffectFailed":
                why = (raw is not None and answer(raw).get("result")) or result.get("error") or res[-1].payload.get("reason")
                raise Told("failed", fixed(f"{name} {'changed nothing' if binding.screen else 'failed upstream'}: {why}",
                                           "to try again, call with a new `idempotency_key`"), str(why).rsplit(" Fix: ", 1)[0])
            if raw is not None and not isinstance(raw, Exception):
                return answer(raw)
            return {k: v for k, v in result.items() if k not in ("ok", "error")}   # answered before: as recorded

        # The upstream's own arguments, as they are; the upstream server validates them.
        fields = {f"a{i}": (Any, Field(None, alias=arg)) for i, arg in enumerate(schema.get("properties") or {})}
        model = create_model(f"{name}ProxyArgs", __base__=_StrictArgs, **fields)

        def proto() -> dict[str, Any]: ...    # only for the SDK to derive the output schema
        out = Tool.from_function(proto, name=name).fn_metadata

        def call(**kw: Any) -> dict[str, Any]:
            try:
                return fn(**{k: v for k, v in kw.items() if v is not None})
            except StillRunning as e:
                raise Told("not_tried", str(e)) from None

        if tb.batch and not tb.read:
            many.append(batch(name, tb, schema, call, str(up.description or name)))
        return Tool(fn=call, name=name, description=str(up.description or name), parameters=schema,
                    fn_metadata=_RawArgs(arg_model=model, output_schema=out.output_schema,
                                         output_model=out.output_model, wrap_output=out.wrap_output),
                    is_async=False)

    def batch(name: str, tb: ToolBinding, one: dict[str, Any], call: Any, about: str) -> Tool:
        """`<tool>_batch` (ADR-0075): many calls of `name` in one request, each decided and sent by itself."""
        item = {**one, "properties": {**one["properties"], "idempotency_key": {
            "type": "string", "description": "Optional, this call's own. Needed only to make the same call more than once."}}}
        takes, needs = item["properties"], set(item.get("required") or [])
        named = tb.new_id or tb.target
        kinds = ("refused", "failed", "unknown", "not_tried")

        def run(calls: Any = None, idempotency_key: Any = None) -> dict[str, Any]:
            if not (isinstance(calls, list) and 0 < len(calls) <= MOST):
                raise ToolError(fixed(f"{name}{BATCH}: `calls` is a list of 1 to {MOST} calls of {name}; nothing was sent",
                                      "send such a list, in parts if there are more"))
            wrong = [str(i) for i, c in enumerate(calls, 1)
                     if not (isinstance(c, dict) and needs <= {k for k, v in c.items() if v is not None} and set(c) <= set(takes))]
            if wrong:
                raise ToolError(fixed(f"{name}{BATCH}: call {', '.join(wrong)} does not have the arguments of {name}; nothing was sent",
                                      f"give each call {', '.join(sorted(needs))}"
                                      + (f", and only {', '.join(sorted(takes))}" if set(takes) != needs else ", and nothing else")))
            calls = [{k: v for k, v in c.items() if v is not None and (v or k != "idempotency_key")} for c in calls]
            same: dict[str, list[int]] = {}
            for i, c in enumerate(calls, 1):
                own = c.get("idempotency_key")            # two on one object with one key count as one call, whatever they ask
                same.setdefault(json.dumps([c.get(named) if named else None, str(own)] if own else c, sort_keys=True, default=str), []).append(i)
            if twice := [" and ".join(map(str, at)) for at in same.values() if len(at) > 1]:
                raise ToolError(fixed(f"{name}{BATCH}: calls {'; '.join(twice)} are the same call, or have the same key; nothing was sent",
                                      "leave one of them, or, to make each, give each its own `idempotency_key`"))
            return each(calls, idempotency_key)

        def each(calls: list[dict[str, Any]], idempotency_key: Any) -> dict[str, Any]:
            until, stopped = time.monotonic() + AT_ONCE, None
            of = [c.get(named) if named else None for c in calls]
            done: list[dict[str, Any]] = []
            rest: dict[str, dict[str, list[int]]] = {k: {} for k in kinds}
            for i, c in enumerate(calls):
                if stopped is None and time.monotonic() >= until:
                    stopped = f"{AT_ONCE:.0f} seconds had passed; ask for these again"
                if stopped is not None:
                    rest["not_tried"].setdefault(stopped, []).append(i)
                    continue
                try:
                    caller = shared_ex.identity.resolve(credentials())
                    if caller is not None:
                        if idempotency_key:                       # a new one makes every call new, with or without its own
                            c = {**c, "idempotency_key": "batch:" + default_key(str(idempotency_key), name, c)}
                        ikey = c.get("idempotency_key") or default_key(caller.actor.id, name, c)
                        asked = (caller.actor.id, tb.action, str(tb.target_value or of[i]), f"proxy:{ikey}")
                        sent_before = sent(shared_ex.store, asked) if shared_ex.store.claimed(asked) else None
                except Exception as e:                            # noqa: BLE001 - what was done before it must still be said
                    stopped = fixed(f"{type(e).__name__}: {e}; nothing was sent", "ask for these again")
                    rest["not_tried"].setdefault(stopped, []).append(i)
                    continue
                if caller is None:                                # the caller, not the call
                    stopped = fixed("Unknown or missing credentials", "connect with a token the proxy's identity knows")
                    if i == 0:
                        raise ToolError(stopped)
                    rest["not_tried"].setdefault(stopped, []).append(i)
                    continue
                try:
                    got, which = call(**c), _which(of, i, named)
                    if "place" in got:                            # a field of the server's has the name of ours
                        which["place"] = i + 1
                    done.append({**which, **got, **which})
                    continue
                except Told as e:
                    kind, why, stop = e.kind, e.why, e.stop
                except Exception as e:                            # noqa: BLE001 - what was done before it must still be said
                    kind, why, stop = "unknown", fixed(f"{type(e).__name__}: {e}", f"read {of[i]} before you ask again"), True
                rest[kind].setdefault(why, []).append(i)
                if stop is None and kind == "unknown":            # one that was asked and sent before is only told again
                    try:
                        stop = sent_before is None or sent(shared_ex.store, asked) != sent_before
                    except Exception:                             # noqa: BLE001 - what was done before it must still be said
                        stop = True
                if stop:
                    stopped = "not sent, since the server did not answer an earlier call here; ask for these again, without that one if it stays so"
            return {"done": done, **{k: [{"why": why, **_which(of, at, named)} for why, at in rest[k].items()] for k in kinds}}

        fields = {"calls": (Any, Field(None)), "idempotency_key": (Any, Field(None))}

        def proto() -> dict[str, Any]: ...
        out = Tool.from_function(proto, name=name).fn_metadata
        rules = describe_rules(ex.d, tb.action or "", ex.d.actions[tb.action])
        return Tool(fn=run, name=f"{name}{BATCH}", description=" ".join([
                        f"Many calls of {name} in one request: use it for more than one. {about.rstrip('.')}.",
                        "Each is decided by itself, in the order given, on what the ones before it changed; those refused "
                        "do not stop the rest, and what is done stays done.", *rules,
                        "The answer puts every call in one list: done, refused, failed, unknown (it may have happened: do not "
                        "send it another way), or not_tried (nothing was sent: ask for these again)."]),
                    parameters={"type": "object", "required": ["calls"], "properties": {
                        "calls": {"type": "array", "minItems": 1, "maxItems": MOST, "items": item},
                        "idempotency_key": {"type": "string", "description": (
                            "Optional. With the same key, a call already made is not made again, wherever it is in the list. Give a "
                            "new one to try a refused or failed call again.")}}},
                    fn_metadata=_RawArgs(arg_model=create_model(f"{name}BatchArgs", __base__=_StrictArgs, **fields),
                                         output_schema=out.output_schema, output_model=out.output_model, wrap_output=out.wrap_output),
                    is_async=False)

    def query(obj: str, spec: dict[str, Any]) -> Tool:
        """`<list>_query` (ADR-0076): one question over the server's whole list, answered here."""
        name = spec["list"]
        about, schema = describe(ex.d, obj, spec)
        text = _text_numbers(binding, name)

        def run(**question: Any) -> dict[str, Any]:
            caller = shared_ex.identity.resolve(credentials())
            if caller is None:
                raise ToolError(fixed("Unknown or missing credentials", "connect with a token the proxy's identity knows"))
            log({"tool": f"{name}{QUERY}", "caller": caller.actor.id, "args": question, "gated": False})
            if not shared_ex.may_read(obj, None, caller):
                raise ToolError(fixed(f"{obj} is hidden from you", "ask someone who may read it"))
            try:
                return ask(ex.d, obj, spec, upstream, question, lambda p: shared_ex.may_read(obj, p, caller), text)
            except (ValueError, ListError) as e:
                raise ToolError(str(e)) from None

        def proto() -> dict[str, Any]: ...
        out = Tool.from_function(proto, name=name).fn_metadata
        fields = {k: (Any, Field(None)) for k in schema["properties"]}
        return Tool(fn=run, name=f"{name}{QUERY}", description=about, parameters=schema, annotations=ToolAnnotations(read_only_hint=True),
                    fn_metadata=_RawArgs(arg_model=create_model(f"{name}QueryArgs", __base__=_StrictArgs, **fields),
                                         output_schema=out.output_schema, output_model=out.output_model, wrap_output=out.wrap_output),
                    is_async=False)

    many += [query(obj, spec) for obj, spec in binding.sync.items() if spec.get("query") and spec["list"] in offered]
    tools = [make(n, tb) for n, tb in binding.tools.items() if n in offered and offered_to_agents(ex.d, tb)]
    return MCPServer(name=f"toprope-proxy:{ex.d.domain}",
                     instructions=(f"The tools of an existing server, under the Toprope declaration '{ex.d.domain}' "
                                   f"v{ex.d.version}: each call is checked against its rules before it is sent, "
                                   "and recorded."),
                     tools=[*tools, *many], **server_kwargs)


def default_key(who: str, tool: str, args: dict[str, Any]) -> str:
    """The key of a call sent without one: the same caller, tool and arguments count as one call."""
    return hashlib.sha256(json.dumps([who, tool, args], sort_keys=True, default=str).encode()).hexdigest()[:32]


def sent(store: Any, key: tuple[Any, ...]) -> set[str]:
    """The upstream calls of the command with this key that were sent. One that was allowed may not have been: the
    proxy stopped first, or the call waits."""
    from ..handoff import EFFECT_PREFIX, WAITING, effect_id
    got = store.kept(key)
    ids = [effect_id(e) for e in got.events if e.type == "EffectRequested"] if isinstance(got, Outcome) else []
    return {i for i in ids if (evs := store.read(EFFECT_PREFIX + i)) and evs[-1].type != WAITING}


def _which(of: list[Any], at: int | list[int], named: str | None) -> dict[str, Any]:
    """Which call(s) of a request an entry is about: by the object, and by the place in the request where
    the object does not tell."""
    ids = [of[i] for i in ([at] if isinstance(at, int) else at)]
    out: dict[str, Any] = {} if named is None else {named: ids[0] if isinstance(at, int) else ids}
    if named is None or any(of.count(x) > 1 for x in ids):
        out["place"] = at + 1 if isinstance(at, int) else [i + 1 for i in at]
    return out


# -- unknown outcomes (ADR-0062 §3) -----------------------------------------------------------------
def unknown_effects(ex: Any, oid: str) -> list[str]:
    """The ids of the effects on this object whose outcome is unknown, one the proxy died in included."""
    from ..handoff import open_effects
    return open_effects(ex.store, oid)


def _hold(ex: Any, oid: str) -> None:
    """Hold an object for a person's decision, until its caller lets the gate go."""
    if not ex.hold(oid, ex.wait):
        raise StillRunning(fixed(f"a call on {oid} is still running", "decide once it has ended"))


def _settle(ex: Any, eid: str, happened: bool, found: dict[str, Any], *, person: Any = None,
            box: Any = None) -> dict[str, Any]:
    """Record what an open call turned out to be, and run its reply: `ok: true` with what was
    `found`, or `ok: false`, as for any failed call. A refused reply leaves it open, unless a
    `person` decides. Returns what was recorded: `happened` is None while it stays open, and is
    what an already applied reply was told, if there was one."""
    from ..handoff import EFFECT_PREFIX, Outbox
    box, last = box or Outbox(ex), ex.store.read(f"{EFFECT_PREFIX}{eid}")[-1]
    p, kept = box.entry(last), last.payload.get("result") or {}    # `kept`: what is known already
    if kept.get("ok") is not happened:
        empty = {"boolean": False, "integer": 0, "number": 0.0, "string": ""}
        reply = ex.d.actions.get(p.event.payload["reply"])
        needs = {k: sp.type for k, sp in reply.params.items() if not sp.optional} if reply else {}
        kept = {"ok": True, "error": ""} if happened else {
            **{k: empty[t] for k, t in needs.items() if t in empty},
            "ok": False, "error": fixed("it did not happen", "send the call again with a new key")}
    if (person is not None and happened and (reply := ex.d.actions.get(p.event.payload["reply"])) is not None
            and not reply.creates):
        now = (ex.lookup(p.event.stream) or (None, {}))[1]        # a person says that it happened, not with what values
        for e in reply.effects:
            for prop, v in (e.set or {}).items():
                name, have = str(v).removeprefix("params."), now.get(prop.removeprefix("target."))
                if v == f"params.{name}" and name in reply.params and name not in kept and have is not None:
                    found = {**found, name: have}                 # so the fact stays as the gate has it
    how = {"read_back": True} if person is None else {"decided_by": person.id}
    box.settle(p, {**kept, **found}, reopen=True, close=person is not None,
               actor=person.ref() if person is not None else None, how=how)
    now = ex.store.read(p.stream)[-1]
    out = {"effect": eid, "object": p.event.stream, "happened": {"EffectSucceeded": True, "EffectFailed": False}.get(now.type),
           "status": now.payload.get("status"), "code": now.payload.get("code"), "reason": now.payload.get("reason")}
    return out if out["happened"] is not False else {**out, "status": "failed", "code": "did-not-happen"}


class _CannotTell(Exception):
    """A read-back does not show what `done` asks."""


def decide_done(node: Any, roots: dict[str, Any], text_numbers: bool = False) -> bool | str:
    """What a read-back's `done` says: True, False, or why it cannot tell. A value that is missing,
    or of another type than what it is compared with, says nothing: `"5" == 5` is not "it did not
    happen" (ADR-0074 §2). `and`, `or`, `any` and `all` still decide when one side is enough, and
    `== null` and `exists()` ask about a missing value. With `text_numbers`, text beside a number
    or a boolean is read as one."""
    from ..expr import Env, EvalError, evaluate
    from ..expr.ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Not
    from ..expr.eval import _times, bound_name

    def kind(v: Any) -> str:
        return "boolean" if isinstance(v, bool) else "number" if isinstance(v, (int, float)) else (
            "list" if isinstance(v, (list, tuple)) else type(v).__name__)

    def name(n: Any) -> str:
        return ", ".join(sorted(p.dotted() for p in paths_read(n))) or "`done`"

    def number(v: Any) -> Any:
        return typed(v, "number") if text_numbers and isinstance(v, str) else v

    def alike(a: Any, b: Any) -> Any:
        """`a` as it compares with `b`: read as `b`'s type when the server sends numbers as text."""
        return typed(a, kind(b)) if text_numbers and isinstance(a, str) and kind(b) in ("number", "boolean") else a

    def same_number(n: Any, a: Any, b: Any) -> None:
        """`"10"` and `"10.0"`, sent as text: one number, or two different names."""
        if isinstance(a, str) and isinstance(b, str) and a != b and kind(number(a)) == "number" and number(a) == number(b):
            raise _CannotTell(f"{name(n)}: {a!r} and {b!r} may be the same number")

    def members(n: Any, a: list[Any], b: list[Any], both: bool) -> tuple[list[Any], list[Any]]:
        """Two lists, each member of `a` (and with `both`, of `b`) having one it can be compared with."""
        if a and b:
            a, b = [next((v for y in b if kind(v := alike(x, y)) == kind(y)), x) for x in a], list(b)
            b = [next((v for x in a if kind(v := alike(y, x)) == kind(x)), y) for y in b]
            ka, kb = {kind(x) for x in a}, {kind(x) for x in b}
            if ka - kb or (both and kb - ka):
                raise _CannotTell(f"{name(n)}: {a!r} and {b!r} are not of the same type")
            for x in a:
                if x not in b:
                    for y in b:
                        same_number(n, x, y)
        return a, b

    def some(votes: Any, wanted: bool) -> bool:
        """`or`/`any` (wanted True) and `and`/`all` (wanted False): one such vote decides."""
        unsure = None
        for vote in votes:
            try:
                if vote() is wanted:
                    return wanted
            except _CannotTell as e:
                unsure = unsure or e
        if unsure:
            raise unsure
        return not wanted

    def truth(n: Any, env: Any) -> bool:
        v = value(n, env)
        if not isinstance(v, bool):
            raise _CannotTell(f"{name(n)} gave {v!r}, not true or false")
        return v

    def value(n: Any, env: Any) -> Any:
        if isinstance(n, Not):
            return not truth(n.operand, env)
        if isinstance(n, Logical):
            return some([lambda: truth(n.left, env), lambda: truth(n.right, env)], n.op == "or")
        if isinstance(n, Compare):
            return compare(n, env)
        if isinstance(n, Call):
            return call(n, env)
        if isinstance(n, Arith):
            a, b = value(n.left, env), value(n.right, env)
            if text_numbers and any(isinstance(x, str) for x in (a, b)):
                a, b = number(a), number(b)
            return evaluate(Arith(n.op, Literal(a), Literal(b)), env)
        if isinstance(n, Neg):
            return evaluate(Neg(Literal(number(value(n.operand, env)))), env)
        return evaluate(n, env)

    def compare(n: Any, env: Any) -> bool:
        null = Literal(None)
        if n.op in ("in", "not_in") and isinstance(n.right, ListLit):       # one member that is it is enough
            found = some([lambda x=x: compare(Compare("==", n.left, x), env) for x in n.right.items], True)
            return found if n.op == "in" else not found
        a, b = _times(value(n.left, env), value(n.right, env))
        if null in (n.left, n.right):
            return evaluate(Compare(n.op, Literal(a), Literal(b)), env)
        if a is None or b is None:
            raise _CannotTell(f"{name(n)}: there is no value to compare")
        if n.op in ("in", "not_in"):
            if isinstance(b, (list, tuple)):
                one, b = members(n, [a], list(b), False)
                a = one[0]
        elif kind(a) == kind(b) == "list":
            a, b = members(n, list(a), list(b), True)
        else:
            a, b = alike(a, b), alike(b, a)
            if kind(a) != kind(b):
                raise _CannotTell(f"{name(n)}: {a!r} and {b!r} are not of the same type")
            if n.op in ("==", "!="):
                same_number(n, a, b)
            elif kind(number(a)) == kind(number(b)) == "number":
                a, b = number(a), number(b)
        return evaluate(Compare(n.op, Literal(a), Literal(b)), env)

    def call(n: Any, env: Any) -> Any:
        if (bound := bound_name(n)) is not None:
            if bound in env.roots:
                raise EvalError(f"{n.name}(): {bound!r} is already a name here; bind another")
            if n.name == "sum":
                raise _CannotTell("sum() is not for `done`")
            items = value(n.args[0], env)
            if not isinstance(items, (list, tuple)):
                raise _CannotTell(f"{name(n.args[0])}: there is no list to look through")
            votes = [lambda x=x: truth(n.args[2], Env({**env.roots, bound: x}, env.clock, env.functions)) for x in items]
            return sum(v() for v in votes) if n.name == "count" else some(votes, n.name == "any")
        args = [value(x, env) for x in n.args]
        if n.name != "exists" and any(x is None for x in args):
            raise _CannotTell(f"{name(n)}: there is no value for {n.name}()")
        if n.name in ("subset", "same") and all(isinstance(x, (list, tuple)) for x in args):
            args = list(members(n, *(list(x) for x in args), n.name == "same"))
        return evaluate(Call(n.name, tuple(Literal(x) for x in args)), env)

    try:
        return truth(node, Env(roots))
    except (_CannotTell, EvalError) as e:
        return str(e)


def resolve_unknown(ex: Any, binding: Binding, upstream: Upstream, *, oid: str | None = None,
                    again: bool = False) -> dict[str, Any]:
    """Read back every open call (on `oid`, or any object) whose tool names `read_back` (ADR-0062 §3,
    ADR-0074 §2). Then send the calls that waited for one, and take the reactions that were held.
    `again` is the proxy's own look, when something is asked of the object: it leaves alone a call known
    to have happened whose reply was refused (each try is recorded), and held reactions, which a tick takes."""
    from ..handoff import EFFECT_PREFIX, OPEN, WAITING, Outbox
    box = Outbox(ex)
    report: dict[str, Any] = {"happened": [], "did_not_happen": [], "still_unknown": [], "sent": [], "waiting": []}
    if not again:
        for eid in box.never_sent():
            now = box.resolution(eid, "effect").payload
            report["did_not_happen"].append({"effect": eid, "object": now["object"], "happened": False, "status": "failed",
                                             "code": "never-sent", "reason": (now.get("result") or {}).get("error")})
    for stream in ex.store.streams():
        if not stream.startswith(EFFECT_PREFIX):
            continue
        last = ex.store.read(stream)[-1]
        if last.type not in OPEN or oid not in (None, last.payload["object"]):
            continue
        if again and last.payload.get("code") == "reply-refused":
            continue
        eid = stream[len(EFFECT_PREFIX):]
        with ex.frame():
            if not ex.hold(last.payload["object"]):                 # its call has not ended
                r = "another call on it is still running"
            else:
                try:
                    r = _find_out(ex, binding, upstream, eid, last, by_itself=again)
                except Exception as e:                              # noqa: BLE001 - one that fails does not stop the others
                    r = f"{type(e).__name__}: {e}"
        if isinstance(r, str):
            report["still_unknown"].append({"effect": eid, "why": r})
        else:
            report["happened" if r["happened"] else "did_not_happen"].append(r)
    tried = box.send_waiting(oid)
    report["sent"] = [r for r in tried if r["result"] != WAITING]
    report["waiting"] = [{"effect": r["effect"], "why": r["reason"]} for r in tried if r["result"] == WAITING]
    if not again:
        report["reactions"] = ex.retry_held()
    return report


def _differs(tb: ToolBinding, ans: dict[str, Any], before: dict[str, Any]) -> bool:
    """Whether a field that `done` looks at is not as it was before the call."""
    def at(data: Any, attrs: tuple[str, ...]) -> Any:
        for k in attrs:
            data = data.get(k) if isinstance(data, dict) else None
        return data
    return any(at(ans, p.attrs) != at(before, p.attrs) for p in paths_read(_done(tb)) if p.root in ("answer", "before"))


def _server_says(ex: Any, tb: ToolBinding, eid: str, says: bool | str, ans: dict[str, Any], asked: Any, params: dict[str, Any],
                 text: bool, by_itself: bool) -> bool | str:
    """What a read-back settles a call to a server that is no screen as, or why it settles nothing.
    The server may still be working on a call whose answer was lost, so "not yet" is no "did not happen":
    - with `settle_after`, only an object as it was before the call, that long after the answer was lost. If
      nobody recorded how it was, a person decides;
    - without it, only when a person runs `--resolve`, as before.
    When the proxy looks by itself, `done` proves nothing if it held before the call already."""
    from ..handoff import EFFECT_PREFIX
    if isinstance(says, str):
        return says
    evs = ex.store.read(f"{EFFECT_PREFIX}{eid}")
    before = next((e.payload["before"] for e in evs if "before" in e.payload), None)
    shown = {k for e in evs for k in e.payload.get("shows", [])}
    gone = shown - set(ans)
    if says:
        if by_itself and shown and gone == shown:
            return "the read shows nothing of what it showed before: it may be an error"
        if by_itself and (gone := gone - {p.attrs[0] for p in paths_read(_done(tb)) if p.root == "answer" and p.attrs}):
            return f"the read no longer shows {', '.join(sorted(gone))}, which it showed before: it may be an error"
        if by_itself and (before is None or decide_done(_done(tb), {"answer": before, "params": params}, text) is True):
            return "nothing shows that it is this call's doing: `done` held before it too, or the object was not read then"
        return True
    wait = duration(tb.read_back.get("settle_after"))
    if wait is None:
        return ("the server may still be working on it, and the binding does not say for how long (`settle_after`)"
                if by_itself else False)
    if before is None:
        return "what the object was before the call was not recorded; a person decides"
    if gone:
        return f"the read no longer shows {', '.join(sorted(gone))}, which it showed before: it may be an error"
    if _differs(tb, ans, before):
        return "the object is neither as before the call nor as the call leaves it"
    lost = next((e.at for e in evs if e.type == "EffectUnknown"), None)
    since = (asked - lost).total_seconds() if lost else (asked - evs[-1].at).total_seconds() - LONGEST     # the proxy died in it
    if since < wait:
        return (f"the object is as before, and the server may take {tb.read_back['settle_after']} after its answer is lost"
                + ("" if lost else f" ({LONGEST:.0f} s after it was sent: the proxy stopped during it)"))
    return False


def _screen_says(ex: Any, tb: ToolBinding, eid: str, says: bool | str, ans: dict[str, Any], asked: Any) -> bool | str:
    """What a screen's read-back settles a call as, or why it settles nothing (ADR-0074 §3). A false
    `done` alone is no "did not happen": someone else may have changed the object after it landed.
    `asked` is when the read-back was asked for: the page may be as old as that."""
    from ..handoff import EFFECT_PREFIX
    evs = ex.store.read(f"{EFFECT_PREFIX}{eid}")
    before = next((e.payload["before"] for e in evs if "before" in e.payload), None)
    if before is None:
        return "what the object was before the call was not recorded; a person decides"
    moved = [k for k in tb.read_back.get("unchanged", []) if k not in ans or ans[k] != before.get(k)]
    if moved:
        return f"{', '.join(moved)} changed too, which the call must leave alone; a person decides"
    if says is True:
        return True

    if _differs(tb, ans, before):
        return f"the object is neither as before the call nor as the call leaves it{f' ({says})' if says else ''}"
    shows = next((e.payload["shows"] for e in evs if "shows" in e.payload), [])
    if gone := [k for k in shows if k not in ans]:                 # another page: it is no sign of anything
        return f"the page does not show {', '.join(gone)}, which it showed before the call"
    ended = next((e.at for e in evs if e.payload.get("ended")), None)
    if ended is None:
        return "the object is as before, but nothing says that the run ended, so it may still be running; a person decides"
    wait = duration(tb.read_back.get("settle_after"))
    if wait is None:
        return "the object is as before, and the binding does not say how long a change may take (`settle_after`)"
    if (asked - ended).total_seconds() < wait:
        return f"the object is as before, and a change may take {tb.read_back['settle_after']} to show"
    return False


def _run_state(upstream: Upstream, tool: str, rid: str) -> str | dict[str, Any]:
    """What the executor says of a run: `running`, `ended`, `unknown` (or anything it does not say
    plainly), or `silent` when it did not answer. When the run ended without submitting, the error
    its call is settled with."""
    try:
        res = upstream.call(tool, {RUN: rid})
    except Exception:                                             # noqa: BLE001 - it may be busy with the run
        return "silent"
    if getattr(res, "is_error", False):
        return "silent"
    said = answer(res)                                            # this tool speaks of the run, not of a page: JSON text will do
    if said.get("status") == "ended" and said.get("submitted") is False:
        return _not_submitted(said)
    return said["status"] if said.get("status") in ("running", "ended") else "unknown"


def _not_submitted(said: dict[str, Any]) -> dict[str, Any]:
    return {"error": fixed(f"the executor submitted nothing: {said.get('reason') or 'it gave no reason'}",
                           "deal with what it names, then send the call again with a new key")}


def _worked_unsaid(ex: Any, who: str, action: str, target: str, params: dict[str, Any]) -> str | None:
    """The last upstream call on `target`, if `who` asked for it with this action and these params, a
    read-back found that it worked, and nobody told them. Asked for again under a new key, it is more
    likely the same change than another one."""
    from ..handoff import EFFECT_PREFIX, effect_id
    evs = ex.store.read(target)
    e = next((e for e in reversed(evs) if e.type == "EffectRequested" and e.payload["service"].startswith(UPSTREAM)), None)
    if e is None or e.actor.get("id") != who or ex.store.claimed(_said(who, target, effect_id(e))):
        return None
    asked = next((c for c in reversed(evs) if c.version < e.version and c.payload.get("action")), None)
    if asked is None or (asked.payload["action"], asked.payload.get("params")) != (action, params):
        return None
    last = ex.store.read(f"{EFFECT_PREFIX}{effect_id(e)}")[-1:]
    return effect_id(e) if last and last[0].type == "EffectSucceeded" and last[0].payload.get("read_back") else None


def _said(who: str, target: str, eid: str) -> tuple[str, str, str, str]:
    return who, "told-it-worked", target, eid


def _say(ex: Any, who: str, target: str, eid: str) -> None:
    """Remember that `who` knows that this call worked."""
    if ex.store.claim(_said(who, target, eid)) is None:
        ex.store.remember(_said(who, target, eid), Outcome("ok"))


def _find_out(ex: Any, binding: Binding, upstream: Upstream, eid: str, last: Any,
              box: Any = None, by_itself: bool = False) -> dict[str, Any] | str:
    """Settle one open call, or say why it stays open. `by_itself`: nobody ran `--resolve`, the proxy looks
    on its own, maybe right after the answer was lost."""
    from ..handoff import OPEN, Outbox
    pl = last.payload
    tool, oid = str(pl.get("service") or "")[len(UPSTREAM):], pl["object"]
    tb, reply = binding.tools.get(tool), ex.d.actions.get(pl["reply"])
    box = box or Outbox(ex)
    # What is known already comes first: the server's answer, or what an earlier settling found. A
    # later look at the object cannot take it back; it only adds what the reply still needs.
    known = (pl.get("result") or {}).get("ok")
    done, ans, found = known, {}, {}
    if known is None and (tb is None or not tb.read_back):
        return f"{tool} has no `read_back`; a person decides"
    evs = ex.store.read(last.stream)
    rid = next((e.payload["run"] for e in evs if "run" in e.payload), None)
    if known is None and binding.run_status and rid and not any(e.payload.get("ended") for e in evs):
        run = _run_state(upstream, binding.run_status, rid)       # before the page is read: one read earlier may be too old
        if run == "running":                                      # whatever the page shows, it may do more
            return "the run is still going; if it never ends, a person decides"
        if run == "silent":                                       # it may be running, as far as anyone knows
            return f"{binding.run_status} did not answer, so the run may still be going; it is asked again, or a person decides"
        if isinstance(run, dict):                                 # the lost answer: nothing was submitted
            return _settle(ex, eid, False, run, box=box)
        if run == "ended":
            box._add(box.entry(last), "EffectUnknown", {
                "service": pl["service"], "reply": pl["reply"], "inputs": pl.get("inputs") or {}, "status": "unknown",
                "code": "unconfirmed", "ended": True, "said_by": binding.run_status}, OPEN)
    if known is not False and tb is not None and tb.read_back and not box.applied(box.entry(last)):
        try:
            asked = ex.clock()
            res = upstream.call(tb.read_back["tool"], {} if tb.target_value else {tb.new_id or tb.target: oid})
            text = tb.text_numbers or binding.tools[tb.read_back["tool"]].text_numbers
            ans = _reading(ex, binding, tb, oid, res)
            roots = {"answer": ans, "params": pl.get("inputs") or {}}
            if binding.screen:
                roots["before"] = next((e.payload["before"] for e in ex.store.read(last.stream) if "before" in e.payload), {})
            says = decide_done(_done(tb), roots, text)
            if binding.screen and known is None:
                says = _screen_says(ex, tb, eid, says, ans, asked)
            elif known is None:
                says = _server_says(ex, tb, eid, says, ans, asked, pl.get("inputs") or {}, text, by_itself)
        except Exception as e:                                      # noqa: BLE001 - still no answer: stays unknown
            says = f"{type(e).__name__}: {e}"
        if says is True and reply is not None:                      # never `id`: it names what was read, not what is made
            found = {k: v for k, v in _as_declared(answer(res), {k: sp.type for k, sp in reply.params.items()}, text).items()
                     if k in reply.params and k != "ok"}
        if known is None:
            if isinstance(says, str):
                return says
            done = says
    r = _settle(ex, eid, bool(done), found, box=box)
    if r["happened"] is None:
        return f"it {'happened' if done else 'did not happen'}, but {pl['reply']} was refused: {r['reason']}"
    obj_type, now = ex.lookup(oid)
    tr = ex.d.transitions.get(obj_type)
    if tr and tr.field in ans and ans[tr.field] == now.get(tr.field) and drift_of(ex, oid):
        _drift_event(ex, oid, obj_type, "DriftClosed", {"stage": ans[tr.field], "effect": eid})
    return r


def resolve_unknown_by_person(ex: Any, eid: str, happened: bool, caller: Any) -> dict[str, Any]:
    """A person decides an unknown effect that cannot be read back (ADR-0062 §3), or drops a call that
    waits and was never sent."""
    from ..handoff import EFFECT_PREFIX, OPEN, WAITING
    if caller is None or caller.actor.kind != "person":
        raise PermissionError(fixed("only a person decides an unknown outcome (ADR-0062 §3)",
                                    "ask the person the agent acts for to decide it"))
    with ex.frame():
        evs = ex.store.read(f"{EFFECT_PREFIX}{eid}")
        if evs:
            _hold(ex, evs[-1].payload["object"])
            evs = ex.store.read(evs[-1].stream)      # its call may have ended while this waited
        if not evs or evs[-1].type not in {WAITING, *OPEN}:
            raise LookupError(fixed(f"{eid} is not an unknown effect", "run `toprope-proxy --resolve` to list the unknown ones"))
        said = [e.payload for e in evs if not e.payload.get("read_back") and not e.payload.get("decided_by")]
        if not happened and any((pl.get("result") or {}).get("ok") for pl in said):
            raise LookupError(fixed(f"the server answered that {eid} worked; only recording it was refused",
                                    f"end the hold with `--resolve-unknown {eid} --happened yes`"))
        from ..gaps import record                 # a person had to find out what the proxy could not (ADR-0063 §1)
        record("around-gate", "proxy:unknown-without-read-back", str(evs[-1].payload.get("service") or ""))
        ex.leave_unsent = ex.services is None            # no upstream is open here
        try:
            return _settle(ex, eid, happened, {}, person=caller.actor)
        finally:
            ex.leave_unsent = False


def confirm_binding(path: str | Path, caller: Any, at: str | None = None, terms: str | None = None) -> str:
    """Record that `caller`, a person, confirmed the binding at `path` as it is now: `confirmed:
    {by, at, sha256}`, replacing any earlier record. A screen's record also says where they checked
    that the system's `terms` allow automated use (ADR-0074 §7); Toprope does not judge them.
    Comments and layout are kept. Returns the hash. `toprope-proxy --confirm-binding` calls it once
    the binding would start."""
    from ..decl import load_yaml
    if caller.actor.kind != "person":
        raise SystemExit(fixed(f"{caller.actor.id} is an agent; only a person confirms a binding (ADR-0041)",
                               "ask the person the agent acts for to run it"))
    b = Binding.load(path)
    terms = (terms or "").strip()
    if b.screen and not terms:
        raise SystemExit(fixed(f"{path} works a system's screen, and nothing says its terms allow that",
                               "check the system's terms, then confirm with `--terms \"<link or note>\"`"))
    rec = {"by": caller.actor.id, "at": at or datetime.now(UTC).isoformat(timespec="seconds"), "sha256": b.digest,
           **({"terms": terms} if terms else {})}
    line = f"confirmed: {json.dumps(rec)}"
    text = Path(path).read_text()
    lines, skipping = [], False
    for ln in text.splitlines():                       # the earlier record, with any lines that continue it
        if re.match(r"^confirmed\s*:", ln):
            skipping = True
            continue
        if skipping and ln[:1] in (" ", "\t"):
            continue
        skipping = False
        lines.append(ln)
    at_upstream = next((i for i, ln in enumerate(lines) if re.match(r"^upstream\s*:", ln)), len(lines))
    lines.insert(at_upstream, line)
    new = "\n".join(lines) + "\n"
    after = load_yaml(new) or {}
    if after.get("confirmed") != rec or digest(after.get("upstream"), after.get("tools"), after.get("sync")) != b.digest:
        raise SystemExit(fixed(f"{path}: the confirmation could not be written so that it reads back",
                               "write `upstream:`, `tools:` and `sync:` as top-level keys, then confirm again"))
    Path(path).write_text(new)
    return b.digest


__all__ = ["DRIFT", "Binding", "resolve_unknown", "resolve_unknown_by_person", "unknown_effects", "StoreLock", "StillRunning", "one_call", "drift_of", "record_from_server", "resolve_drift", "sync", "ToolBinding", "Upstream", "UpstreamServices", "answer", "build_proxy", "check",
           "confirm_binding", "decide_done", "digest", "guard", "register"]
