"""Levels the harness runs at (ADR-0010 §4): the model interpreter, Execution, an MCP client
against the generated server, and a person's form posts to `toprope-shell` (ADR-0068 §4). Each gives the same synchronous interface, so one test runs
unchanged on every level, and parity is a plain comparison of what they return."""

from __future__ import annotations

import asyncio
import html
import json
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote, unquote

from ..decl.models import Domain
from ..exec import Execution
from ..identity import Caller, StaticIdentity
from ..kernel import KERNEL
from ..semantics.model import ReferenceModel
from ..semantics.types import Actor, Command, Event, Outcome
from ..store import EventStore, MemoryEventStore
from ..errors import fixed

Observed = dict[str, Any]   # {"status", "code"?, "reason"?, "state"?}: what a caller sees


def observed(o: Outcome) -> Observed:
    """The caller-visible outcome, normalized through JSON (the shape MCP returns)."""
    from ..adapters.mcp import outcome_json
    return json.loads(json.dumps(outcome_json(o)))


READER = Actor("harness-reader", "person", ())   # reads state through MCP; holds no role


def token(actor: Actor) -> str:
    return f"harness:{actor.id}"


class Surface(ABC):
    name: str
    # What parity compares with the model: None, the whole observation (Toprope's own levels); an
    # attached implementation (ADR-0060 §5) is held to the status, the code and the state.
    compares: tuple[str, ...] | None = None

    @abstractmethod
    def seed(self, obj: str, data: dict[str, Any]) -> None:
        """Setup only: load an object as a fixture, not through an action."""

    @abstractmethod
    def do(self, actor: Actor, action: str, target: str, params: dict[str, Any], key: str) -> Observed: ...

    def do_as(self, caller: Caller, action: str, target: str, params: dict[str, Any], key: str) -> Observed:
        """An agent's command, on behalf of a person under a grant (ADR-0016)."""
        raise NotImplementedError

    @abstractmethod
    def state(self, oid: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def allowed(self, actor: Actor, oid: str) -> list[str] | None:
        """The actions the actor may take on the object; None where the level does not say."""

    @abstractmethod
    def lookup(self, oid: str) -> tuple[str, dict[str, Any]] | None:
        """For the harness's own invariant checks: (type, state) of any object."""

    def events(self, oid: str) -> list[Event] | None:
        """The stored event stream, where the level has one."""
        return None

    def close(self) -> None:
        pass


class ModelSurface(Surface):
    name = "model"

    def __init__(self, d: Domain, clock: Callable[[], datetime], store: EventStore | None = None):
        self.m = ReferenceModel(d, store or MemoryEventStore(), clock=clock, seed_world=False)

    def seed(self, obj, data):
        self.m.seed(obj, data, only_if_new=True)

    def do(self, actor, action, target, params, key):
        return observed(self.m.execute(Command(actor, action, target, dict(params), key)))

    def approved(self, target, obj, actor, action, params):
        """Record an approval given earlier, whatever the gate would say of it now: a recorded one stands until its
        object changes. An actor here has one role, and an approval that counted did so for that role."""
        self.m.store.append(target, self.m.store.version(target), [Event(
            "ApprovalRecorded", target, obj, kind="approval", at=self.m.clock(), actor=actor.ref(), domain_version=self.m.d.version,
            payload={"action": action, "params": params, "person": actor.id, "counts": list(actor.roles)})])

    def do_as(self, caller, action, target, params, key):
        return observed(self.m.execute(Command(caller.actor, action, target, dict(params), key,
                                               on_behalf_of=caller.on_behalf_of, grant=caller.grant)))

    def state(self, oid):
        return self.m.state(oid)

    def allowed(self, actor, oid):
        return self.m.allowed_actions(oid, actor)

    def lookup(self, oid):
        return self.m.lookup(oid)

    def events(self, oid):
        return self.m.store.read(oid)


class _Identities(StaticIdentity):
    """Every world actor gets a token. Tokens are added as actors appear."""

    def __init__(self):
        super().__init__({})

    def add(self, actor: Actor) -> str:
        if token(actor) not in self._callers:                    # an agent is there already, with its principal and grant
            self._callers[token(actor)] = Caller(actor)
        return token(actor)

    def add_caller(self, caller: Caller) -> str:
        self._callers[token(caller.actor)] = caller
        return token(caller.actor)


class ExecutionSurface(Surface):
    name = "execution"

    def __init__(self, d: Domain, clock: Callable[[], datetime], store: EventStore | None = None):
        self.ids = _Identities()
        self.ex = Execution(d, store or MemoryEventStore(), self.ids, clock=clock)

    def seed(self, obj, data):
        self.ex.seed(obj, data)

    def do(self, actor, action, target, params, key):
        if actor.id == KERNEL:   # a kernel reply never comes through credentials (ADR-0028)
            return observed(self.ex.receive_kernel_reply(key, action, target, dict(params)))
        if actor.kind == "system":   # an operation's worker: no credentials either (ADR-0060 §2)
            return observed(self.ex._as_system(action, target, key, params=dict(params)))
        return observed(self.ex.submit(self.ids.add(actor), action, target, dict(params), key))

    def do_as(self, caller, action, target, params, key):
        return observed(self.ex.submit(self.ids.add_caller(caller), action, target, dict(params), key))

    def state(self, oid):
        return self.ex.state(oid)

    def allowed(self, actor, oid):
        return self.ex.allowed_actions(oid, actor if actor.kind == "system" else Caller(actor))

    def lookup(self, oid):
        return self.ex.lookup(oid)

    def events(self, oid):
        return self.ex.history(oid)


class MCPSurface(ExecutionSurface):
    """An in-process MCP client session against `build_server`, on its own event loop thread.
    Setup (seeding) goes to the Execution behind the server; every action and read under test
    goes through MCP tools."""
    name = "mcp"

    def __init__(self, d: Domain, clock: Callable[[], datetime], store: EventStore | None = None,
                 build: Callable[..., Any] | None = None):
        super().__init__(d, clock, store)
        from mcp import Client

        from ..adapters.mcp import build_server
        self._token: str | None = None
        server = (build or build_server)(self.ex, lambda: self._token)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        ready = threading.Event()

        async def session():
            # One task owns the session from enter to exit (anyio cancel scopes require it).
            self._stop = asyncio.Event()
            async with Client(server) as c:
                self._client = c
                ready.set()
                await self._stop.wait()

        self._session = asyncio.run_coroutine_threadsafe(session(), self._loop)
        if not ready.wait(30):
            self._session.result(timeout=1)   # surface the startup error
            raise RuntimeError(fixed("the MCP session did not start",
                                     "run the MCP adapter alone (`toprope-mcp`) to see why it does not start"))

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=60)

    def _tool(self, actor: Actor | None, name: str, args: dict[str, Any]) -> Any:
        self._token = self.ids.add(actor) if actor else None
        res = self._call(self._client.call_tool(name, args))
        if res.is_error:
            return {"status": "error", "reason": res.content[0].text if res.content else ""}
        sc = res.structured_content
        if isinstance(sc, dict) and set(sc) == {"result"}:
            return sc["result"]
        return sc if sc is not None else json.loads(res.content[0].text)

    def do(self, actor, action, target, params, key):
        if actor.kind == "system":   # the kernel and an operation's worker are not MCP callers
            return super().do(actor, action, target, params, key)
        spec = self.ex.d.actions[action]
        arg = "new_id" if spec.creates else "target_id"
        return self._tool(actor, action, {arg: target, "idempotency_key": key, **params})

    def do_as(self, caller, action, target, params, key):
        self.ids.add_caller(caller)
        spec = self.ex.d.actions[action]
        arg = "new_id" if spec.creates else "target_id"
        return self._tool(caller.actor, action, {arg: target, "idempotency_key": key, **params})

    def allowed(self, actor, oid):
        if actor.kind == "system":
            return super().allowed(actor, oid)
        return self._tool(actor, "allowed_actions", {"object_id": oid})

    def state(self, oid):
        st = self._tool(READER, "get_object", {"object_id": oid})
        return None if set(st) == {"error"} else st

    def close(self):
        try:
            self._loop.call_soon_threadsafe(self._stop.set)
            self._session.result(timeout=30)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(5)


class ShellSurface(ExecutionSurface):
    """A person's form posts to `toprope-shell` (ADR-0068 §4), each person signed in with their
    own session. What is compared is what the outcome page shows: its words (done, pending, refused
    with the code and reason) must say what the gate returned, which the page also carries. The
    actions a person may take are read from the detail page. Setup and state reads go to the
    Execution behind the shell; agents and the system are not shell callers (they use MCP, or
    run inside), so their commands go to Execution as well."""
    name = "shell"

    def __init__(self, d: Domain, clock: Callable[[], datetime], store: EventStore | None = None):
        super().__init__(d, clock, store)
        from starlette.testclient import TestClient

        from ..shell import build_app
        self._app = build_app(self.ex)
        self._new = lambda: TestClient(self._app, base_url="http://127.0.0.1:8766")
        self._people: dict[str, tuple[Any, str]] = {}          # token -> (client, form token)

    def _person(self, actor: Actor) -> tuple[Any, str]:
        tok = self.ids.add(actor)
        if tok not in self._people:
            c = self._new()
            r = c.post("/login", data={"token": tok}, follow_redirects=False)
            if r.status_code != 303:
                raise RuntimeError(fixed(f"the shell did not sign in {actor.id}: {r.status_code}",
                                         "run `toprope-shell` with this declaration and sign in to see why"))
            page = c.get("/").text
            self._people[tok] = (c, page.split('name="form_token" value="')[1].split('"')[0])
        return self._people[tok]

    @staticmethod
    def _fields(name: str, v: Any) -> list[tuple[str, str]]:
        """A param as a browser posts it: text, one entry per value of a list."""
        def text(x: Any) -> str:
            if isinstance(x, bool):
                return "true" if x else "false"
            return x if isinstance(x, str) else json.dumps(x)
        if v is None:
            return []
        if isinstance(v, list):
            return [(name, text(x)) for x in v] or [("_many_" + name, "1")]
        return [(name, text(v))]

    def do(self, actor, action, target, params, key):
        if actor.kind != "person":   # the kernel, the worker and agents do not use the shell
            return super().do(actor, action, target, params, key)
        c, form_token = self._person(actor)
        spec = self.ex.d.actions[action]
        path = (f"/o/{quote(spec.creates)}/new/{quote(action)}" if spec.creates
                else f"/o/{quote(spec.target)}/{quote(target, safe='')}/do/{quote(action)}")
        form: dict[str, list[str]] = {"form_token": [form_token], "_key": [key]}
        if spec.creates:
            form["_new_id"] = [target]
        for p, v in params.items():
            for k, x in self._fields(p, v):
                form.setdefault(k, []).append(x)
        r = c.post(path, data=form)
        raw = re.search(r"<pre id=outcome>(.*?)</pre>", r.text, re.DOTALL)
        if r.status_code != 200 or raw is None:
            return {"status": "error", "reason": fixed(f"the shell answered {r.status_code} without an outcome",
                                                       "open the same form in `toprope-shell` to see what it shows")}
        got = json.loads(html.unescape(raw.group(1)))
        return got if self._words(r.text) == self._said(got) else {
            "status": "error", "reason": fixed(f"the shell's page says {self._words(r.text)}, the gate returned "
                                               f"{self._said(got)}", "make `Shell.outcome` word the gate's outcome")}

    @staticmethod
    def _said(got: dict[str, Any]) -> tuple[Any, Any, Any]:
        """What the outcome page must say of `got`: its status, a refusal's code, and the reason."""
        refused = got["status"] not in ("ok", "pending")
        return (got["status"], got.get("code") if refused else None, got.get("reason") if got["status"] != "ok" else None)

    @staticmethod
    def _words(page: str) -> tuple[Any, Any, Any]:
        """What the outcome page says in words, for a person (`Shell.outcome`)."""
        status = re.search(r"data-status='?([a-z-]+)", page)
        code = re.search(r"Refused \((.*?)\)\.", page)
        why = re.search(r"<p class=why>(.*?)</p>", page, re.DOTALL)
        return (status.group(1) if status else None, code.group(1) if code else None,
                html.unescape(why.group(1)) if why else None)

    def allowed(self, actor, oid):
        found = self.ex.lookup(oid)
        if actor.kind != "person" or found is None:
            return super().allowed(actor, oid)
        c, _ = self._person(actor)
        page = c.get(f"/o/{quote(found[0])}/{quote(oid, safe='')}").text
        return [unquote(m) for m in re.findall(r"/do/([^']+)'>You may</a>", page)]

    def close(self):
        for c, _ in self._people.values():
            c.close()


def compared(obs: Any, fields: tuple[str, ...] | None) -> Any:
    """The part of an observation a level is compared on (`Surface.compares`)."""
    if fields is None or not isinstance(obs, dict):
        return obs
    out = {k: obs.get(k) for k in fields if k != "state"}
    if "state" in fields and obs.get("status") == "ok":
        out["state"] = obs.get("state")
    return out


LEVELS: dict[str, type[Surface]] = {"model": ModelSurface, "execution": ExecutionSurface, "mcp": MCPSurface,
                                    "shell": ShellSurface}
