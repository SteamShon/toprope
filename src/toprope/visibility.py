"""What a caller may see of an object (ADR-0042 §3, ADR-0073).

Every surface that shows an object, its history or a fact about it goes through `visible` and
`visible_events`. Stage 1 (ADR-0073 §1): loading refuses `read`, so `declared` lets everyone read
everything and nothing changes; a test hides a property by giving `Execution.may_read` its own rule.
Stage 2 opens `read` in the declaration, and `declared` then applies it with no change here.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

from .identity import Caller
from .semantics.interpreter import OBSERVED_AT
from .types import Actor, Event

# (object type, property or None for the object itself, caller) -> may the caller read it?
# A rule reads only `caller.actor` and `caller.on_behalf_of`.
MayRead = Callable[[str, "str | None", Caller], bool]

# Keys of a projected state that are not properties but hold one entry per property.
_PER_PROPERTY = (OBSERVED_AT,)


def _meets(roles: list[str] | None, who: Actor | None) -> bool:
    return roles is None or who is None or bool(set(roles) & set(who.roles))


def declared(d: Any) -> MayRead:
    """ADR-0042 §3: without `read`, every role may read; an agent must meet it for itself and for
    its principal. The gate, invariants, the harness, `system` and `external:kernel` read state
    directly and never pass through here (a caller is always a person or an agent)."""
    def may_read(obj: str, prop: str | None, c: Caller) -> bool:
        o = d.objects.get(obj)
        if o is None:
            return True
        if prop is None:
            roles = o.read
        else:
            p = o.properties.get(prop)
            roles = p.read if p is not None else None
        return _meets(roles, c.actor) and (c.actor.kind != "agent" or _meets(roles, c.on_behalf_of))
    return may_read


def hidden(d: Any, obj: str, c: Caller, may_read: MayRead) -> set[str]:
    """The properties of `obj` the caller may not read."""
    o = d.objects.get(obj)
    return {n for n in (o.properties if o is not None else {}) if not may_read(obj, n, c)}


def visible(d: Any, obj: str, state: dict[str, Any] | None, c: Caller,
            may_read: MayRead) -> dict[str, Any] | None:
    """The object as the caller may see it: None when it may not read the type (reported as not
    found), else the state without the properties it may not read."""
    if state is None or not may_read(obj, None, c):
        return None
    out = hidden(d, obj, c, may_read)
    if not out:
        return state
    seen = {k: v for k, v in state.items() if k not in out}
    for k in _PER_PROPERTY:
        if isinstance(seen.get(k), dict):
            seen[k] = {p: v for p, v in seen[k].items() if p not in out}
    return seen


def visible_events(d: Any, obj: str, events: list[Event], c: Caller,
                   may_read: MayRead) -> list[Event]:
    """An object's events as the caller may see them: none when it may not read the type. An
    event that changes a hidden property loses that change, and its params, which may carry it
    under another name."""
    if not may_read(obj, None, c):
        return []
    out = hidden(d, obj, c, may_read)
    if not out:
        return events
    seen = []
    for e in events:
        changes = e.payload.get("changes")
        if isinstance(changes, dict) and out & set(changes):
            payload = {**e.payload, "changes": {k: v for k, v in changes.items() if k not in out},
                       "params": "hidden: it sets a property you may not read"}
            e = dataclasses.replace(e, payload=payload)
        seen.append(e)
    return seen


__all__ = ["MayRead", "declared", "hidden", "visible", "visible_events"]
