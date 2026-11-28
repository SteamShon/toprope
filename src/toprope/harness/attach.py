"""Attach an implementation that already exists as a harness level (ADR-0060 §5).

Nothing is generated from the declaration. The implementation keeps its own transition logic, and
the harness checks it against the declaration: cell tests, invariants, parity with the model,
exploration and mutants run on it as on Toprope's own execution.

Most implementations of a state machine have a pure core:

    decide(command, state) -> list[event] | Refused     # what happens, or why not
    evolve(state, event) -> state                       # fold one event into the state

`PureSurface` wraps such a pair. It keeps each object's state and events in memory, and answers an
idempotency key it has seen with the stored outcome. In the calls it makes:
- `command` is `{"action", "target", "params", "actor": {"id", "kind", "roles"}}`;
- `state` is the target's current state, a dict with its `id`, or None if it does not exist;
- an event is any dict;
- a refusal names one of Toprope's codes (`docs/harness.md`, *Attaching an implementation*), so a
  cell test can tell a matrix refusal from a precondition's.

`toprope-harness --surface MODULE:FACTORY` adds the level `impl`, built by `FACTORY(domain, clock)`,
which returns any `Surface`: a `PureSurface`, or a class of your own for an implementation that is
not pure (one that calls a database, say).

An attached level is compared with the model on what an implementation can be asked to match:
the outcome's status, its code, and on success the object's state. Reasons are its own words, and
its events are its own shape.
"""

from __future__ import annotations

import copy
import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..decl.models import Domain
from ..errors import fixed
from ..semantics.types import Actor
from .surfaces import Observed, Surface

Decide = Callable[[dict[str, Any], "dict[str, Any] | None"], Any]
Evolve = Callable[["dict[str, Any] | None", dict[str, Any]], dict[str, Any]]
Factory = Callable[[Domain, Callable[[], datetime]], Surface]
COMPARED = ("status", "code", "state")      # what parity compares on an attached level


@dataclass(frozen=True)
class Refused:
    """`decide`'s answer when the command may not happen. `code` is Toprope's: `actor`, `matrix`,
    `not-applicable`, a precondition's or a rule's id, `invariant-guard`, `invalid-command`,
    `not-found`, `exists`."""
    code: str
    reason: str = ""
    status: str = "denied"          # "denied" for the domain's refusals; "rejected" for a bad command


class PureSurface(Surface):
    """A harness level around a pure `decide` and `evolve` (see the module's text)."""
    name = "impl"
    compares = COMPARED

    def __init__(self, domain: Domain, clock: Callable[[], datetime], *, decide: Decide, evolve: Evolve,
                 allowed: Callable[[dict[str, Any], str, dict[str, Any]], list[str]] | None = None):
        self.d, self.clock = domain, clock
        self._decide, self._evolve, self._allowed = decide, evolve, allowed
        self._objects: dict[str, tuple[str, dict[str, Any]]] = {}
        self._events: dict[str, list[dict[str, Any]]] = {}
        self._seen: dict[tuple[str, str, str, str], Observed] = {}

    @staticmethod
    def _actor(actor: Actor) -> dict[str, Any]:
        return {"id": actor.id, "kind": actor.kind, "roles": list(actor.roles)}

    def seed(self, obj, data):
        self._objects.setdefault(data["id"], (obj, copy.deepcopy(data)))

    def do(self, actor, action, target, params, key):
        k = (actor.id, action, target, key)
        if k in self._seen:
            return copy.deepcopy(self._seen[k])
        spec = self.d.actions.get(action)
        found = self._objects.get(target)
        state = copy.deepcopy(found[1]) if found and (spec is None or spec.creates or found[0] == spec.object_type) else None
        cmd = {"action": action, "target": target, "params": copy.deepcopy(dict(params)), "actor": self._actor(actor)}
        out = self._decide(cmd, state)
        if isinstance(out, Refused):
            o: Observed = {"status": out.status, "code": out.code}
            if out.reason:
                o["reason"] = out.reason
        elif isinstance(out, list):
            new = state
            for ev in out:
                new = self._evolve(copy.deepcopy(new), copy.deepcopy(ev))
            if out:
                obj = spec.object_type if spec else (found[0] if found else "?")
                self._objects[target] = (obj, copy.deepcopy(new))
                self._events.setdefault(target, []).extend(copy.deepcopy(out))
            o = {"status": "ok", "state": copy.deepcopy(new)}
        else:
            raise TypeError(fixed(f"decide() returned {type(out).__name__} for {action} on {target}",
                                  "return a list of events, or Refused(code, reason)"))
        self._seen[k] = copy.deepcopy(o)
        return o

    def state(self, oid):
        found = self._objects.get(oid)
        return copy.deepcopy(found[1]) if found else None

    def allowed(self, actor, oid):
        found = self._objects.get(oid)
        if self._allowed is None or found is None:
            return None             # not asked of this implementation: no parity on it
        return list(self._allowed(self._actor(actor), found[0], copy.deepcopy(found[1])))

    def lookup(self, oid):
        found = self._objects.get(oid)
        return (found[0], copy.deepcopy(found[1])) if found else None

    def snapshot(self) -> dict[str, tuple[str, dict[str, Any]]]:
        return copy.deepcopy(self._objects)


def load_factory(spec: str) -> Factory:
    """`MODULE:FACTORY` (a module on the path, or a file `path/to/impl.py:FACTORY`)."""
    mod_name, sep, attr = spec.rpartition(":")
    if not sep or not mod_name or not attr:
        raise ValueError(fixed(f"--surface {spec!r} is not MODULE:FACTORY",
                               "give the module and the factory, e.g. myimpl.harness:surface"))
    if mod_name.endswith(".py"):
        import importlib.util
        from pathlib import Path
        p = Path(mod_name)
        s = importlib.util.spec_from_file_location(p.stem, p)
        if s is None or s.loader is None:
            raise ValueError(fixed(f"cannot load {mod_name}", "give an existing Python file"))
        mod = importlib.util.module_from_spec(s)
        s.loader.exec_module(mod)
    else:
        mod = importlib.import_module(mod_name)
    f = getattr(mod, attr, None)
    if not callable(f):
        raise ValueError(fixed(f"{mod_name} has no callable {attr}", "name a function FACTORY(domain, clock) -> Surface"))
    return f


__all__ = ["COMPARED", "Factory", "PureSurface", "Refused", "load_factory"]
