"""The leak check (ADR-0073 §2): no surface gives a caller a value it may not read.

For each property some role may not read, every fixture of its type gets a value that appears
nowhere else (a number or a text; an enum or a boolean cannot be told apart, so it is skipped and
listed). Every role then tries every action on every object, so refusals and attempts are written.
A person with the role that may not read it then reads through every surface: Execution's reads,
the MCP tools and the shell's pages. A surface that shows the seeded value is a leak.

Stage 1: the declaration cannot say `read`, so a rule is given (`may_read`); stage 2 runs this on
every domain that declares `read`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from ..decl.models import Domain
from ..identity import Caller, StaticIdentity
from ..semantics.types import Actor
from ..store import MemoryEventStore
from ..visibility import MayRead

UNIQUE = 7_390_000            # seeds count up from here; nothing in a declaration should hold them


def _person(role: str | None) -> Caller:
    return Caller(Actor(f"leak-{role or 'none'}", "person", (role,) if role else ()))


def _seeds(d: Domain, may_read: MayRead) -> tuple[dict[tuple[str, str], Any], list[str]]:
    """(the seed of each property some role may not read; what was skipped)."""
    seeds: dict[tuple[str, str], Any] = {}
    skipped: list[str] = []
    n = 0
    callers = [_person(r) for r in [*d.roles, None]]
    for obj, o in d.objects.items():
        for name, p in o.properties.items():
            if all(may_read(obj, name, c) and may_read(obj, None, c) for c in callers):
                continue
            if p.type in ("integer", "number"):
                n += 1
                seeds[(obj, name)] = UNIQUE + n
            elif p.type == "string":
                n += 1
                seeds[(obj, name)] = f"leak-{UNIQUE + n}"
            else:
                skipped.append(f"{obj}.{name}: a {p.type or 'enum'} value cannot be told apart from others")
    return seeds, skipped


def _seeded(d: Domain, seeds: dict[tuple[str, str], Any]) -> Domain:
    copy = d.model_copy(deep=True)
    for fx in copy.world.fixtures:
        ((obj, data),) = fx.items()
        for (o, p), v in seeds.items():
            if o == obj:
                data[p] = v
    return copy


def leaks(d: Domain, may_read: MayRead, *, now: datetime | None = None) -> dict[str, Any]:
    """Run the check. Returns {"leaks": [{coordinate, role, surface}], "checked": n, "skipped": [...]}."""
    from mcp import Client
    from starlette.testclient import TestClient

    from ..adapters.mcp import build_server
    from ..exec import Execution
    from ..shell import build_app
    seeds, skipped = _seeds(d, may_read)
    if not seeds:
        return {"leaks": [], "checked": 0, "skipped": skipped}
    callers = {f"tok-{r or 'none'}": _person(r) for r in [*d.roles, None]}
    at = now or datetime.now(timezone.utc)
    ex = Execution(_seeded(d, seeds), MemoryEventStore(), StaticIdentity(callers), clock=lambda: at)
    ex.may_read = may_read
    ex.seed_world()
    ids = [(obj, oid) for obj in d.objects for oid in ex.store.streams_of(obj)]
    for tok in callers:                                   # write refusals and attempts as everyone
        for obj, oid in ids:
            for name, a in d.actions.items():
                if a.target == obj:
                    ex.submit(tok, name, oid, {}, f"leak-{tok}-{name}-{oid}")
    found: list[dict[str, Any]] = []

    def look(text: str, c: Caller, surface: str) -> None:
        for (obj, prop), v in seeds.items():
            if (not may_read(obj, prop, c) or not may_read(obj, None, c)) and str(v) in text:
                found.append({"coordinate": f"{obj}.{prop}", "role": (c.actor.roles or ("none",))[0],
                              "surface": surface})

    def dump(x: Any) -> str:
        return json.dumps(x, default=lambda o: getattr(o, "__dict__", str(o)), ensure_ascii=False)

    for tok, c in callers.items():
        for obj, oid in ids:
            look(dump(ex.view(oid, c)), c, f"execution view {oid}")
            look(dump(ex.view_history(oid, c)), c, f"execution history {oid}")
            look(dump(ex.view_attempts(oid, c)), c, f"execution attempts {oid}")
            look(dump(ex.action_options(oid, c)), c, f"execution action_options {oid}")

        async def mcp_reads() -> list[tuple[str, str]]:
            out = []
            async with Client(build_server(ex, lambda: tok)) as m:
                for obj, oid in ids:
                    for tool, args in [("get_object", {}), ("history", {}), ("attempts", {}), ("allowed_actions", {})]:
                        r = await m.call_tool(tool, {"object_id": oid, **args})
                        out.append((f"mcp {tool} {oid}", dump([getattr(x, "text", "") for x in r.content])))
                    for prop in d.objects[obj].properties:
                        r = await m.call_tool("read_fact", {"object_id": oid, "property": prop})
                        out.append((f"mcp read_fact {oid}.{prop}", dump([getattr(x, "text", "") for x in r.content])))
                    for name, a in d.actions.items():
                        if a.target == obj:
                            r = await m.call_tool(name, {"target_id": oid, "idempotency_key": f"leak-mcp-{tok}-{name}-{oid}"})
                            out.append((f"mcp {name} {oid}", dump([getattr(x, "text", "") for x in r.content])))
            return out
        for surface, text in asyncio.run(mcp_reads()):
            look(text, c, surface)

        browser = TestClient(build_app(ex), base_url="http://127.0.0.1:8766")
        if browser.post("/login", data={"token": tok}, follow_redirects=False).status_code == 303:
            pages = ["/", *(f"/o/{obj}" for obj in d.objects)]
            for obj, oid in ids:
                pages += [f"/o/{obj}/{oid}", *(f"/o/{obj}/{oid}/do/{n}" for n, a in d.actions.items() if a.target == obj)]
            for page in pages:
                look(browser.get(page).text, c, f"shell {page}")
    return {"leaks": found, "checked": len(seeds), "skipped": skipped}


__all__ = ["leaks"]
