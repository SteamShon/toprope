"""A second search, on the model alone, where the first found no break.

The first search (`joint.py`, `explore.py`) takes each action with one set of params and makes no
object. This one takes what the TLA+ export takes: every value it tries for a param (an optional one
also left out), every actor, and each creating action once, which makes `new-<Type>`. So a break that
TLC can find is one the harness can find where TLC is not configured.

It also reports a move that the gate's invariant guard stops, when everything before the guard let it
through: for an action, a step of an operation, a reaction or a timer. The declaration allows a move
that its own invariant forbids (as `explore.py` reports it, and TLC).

Objects of a declaration that is not joint do not meet, so each is searched alone: a sum of the
objects' states, not a product. The search is bounded by depth and by the number of commands it
takes, never by time, and goes breadth-first: what it finds is a shortest one.
"""

from __future__ import annotations

import copy
import itertools
from collections import deque
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ..semantics import refusals
from .joint import Joint, Run, State, _freeze, is_joint

if TYPE_CHECKING:
    from .run import Harness

MAX_COMMANDS = 4_000


class OutOfCommands(Exception):
    pass


class Wider(Joint):
    def __init__(self, h: Harness, max_commands: int = MAX_COMMANDS):
        from ..tla import Unsupported, model_actors, tried, tried_in_operation
        super().__init__(h)
        self.joint, self.left, self.focus = is_joint(self.d), max_commands, None
        self.actors = {r: a for r, a in sorted(model_actors(self.d).items()) if not (self.joint and r == "system")}
        self.filled: tuple[Any, Any] | None = None
        ids = sorted({a.id for a in self.actors.values() if a.kind == "person"})
        self.values: dict[str, list[dict[str, Any]]] = {}
        self.op_values: dict[str, list[dict[str, Any]]] = {}
        for into, specs, how in ((self.values, self.d.actions, tried), (self.op_values, self.d.operations, tried_in_operation)):
            for name, spec in specs.items():
                try:
                    into[name] = _combinations(how(self.d, spec, ids, self.joint))
                except Unsupported:                # no value to give a param: the first search tried what there is
                    into[name] = []

    def _do(self, st: State, actor: Any, action: str, target: str, params: dict[str, Any], key: str,
            label: str) -> tuple[dict[str, Any], dict[str, tuple[str, dict[str, Any]]]]:
        """As in the first search, but a world is filled once per state: a refused command changes nothing, and most are."""
        if self.left <= 0:
            raise OutOfCommands
        self.left -= 1
        at = (st.objects, st.approved)
        if self.filled is None or self.filled[0] != at:
            self.empty()
            self.filled = (at, self._surface(st))
        s = self.filled[1]
        before = len(s.events(target) or []) if s.lookup(target) else 0
        o = s.do(actor, action, target, params, f"{key}{self.left}")
        if o.get("status") not in ("ok", "pending"):
            self.outbox = []
            return o, st.data()
        objects = {oid: s.lookup(oid) for oid in {oid for oid, _, _ in st.objects} | {target}}
        self.outbox = [dict(e.payload) for e in (s.events(target) or [])[before:]
                       if e.kind == "outbox" and e.type == "HandoffRequested"]
        self.empty()
        return o, {k: v for k, v in objects.items() if v is not None}

    def empty(self) -> None:
        if self.filled is not None:
            self.filled[1].close()
        self.filled = None

    def _action_moves(self, st: State, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[tuple[dict[str, Any], State]]:
        out = []
        for name, a in self.d.actions.items():
            new = f"new-{a.creates}"
            targets = ([new] if new not in objects else []) if a.creates is not None else \
                sorted(oid for oid, (obj, _) in objects.items() if obj == a.target)
            for oid in targets:
                if self.focus not in (None, oid):
                    continue
                tr = self.d.transitions.get(a.object_type)
                frm = objects[oid][1].get(tr.field) if tr and oid in objects else None
                for params in self.values[name]:
                    if not self._there(a.params, params, objects):
                        continue
                    for role, actor in self.actors.items():
                        o, after = self._do(st, actor, name, oid, copy.deepcopy(params), "w", f"{role} {name} {oid}")
                        move = {"actor": f"{role} {actor.id}", "action": name, "target": oid, "from": frm, "outcome": "ok",
                                "handoffs": self.outbox, **({"params": params} if params else {})}
                        if o.get("status") == "ok":
                            out.append((move, replace(st, objects=_freeze(after))))
                        elif o.get("code") == "invariant-guard":
                            out.append(({**move, "outcome": "invariant-guard", "guard": o.get("reason")}, st))
                        elif o.get("status") == "pending" and params == self.h.planner.params(a):
                            out.append(({**move, "outcome": "pending"},       # an approval is kept with the default params
                                        replace(st, approved=tuple(sorted({*st.approved, (oid, name, role)})))))
        return out

    def _op_params(self, op: Any, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        name = next(n for n, o in self.d.operations.items() if o is op)
        return [p for p in self.op_values[name] if self._there(op.params, p, objects)]

    @staticmethod
    def _there(specs: dict[str, Any], params: dict[str, Any], objects: dict) -> bool:
        """A `ref` names no object the search has not made yet."""
        return all(x in objects or not str(x).startswith("new-") for p, v in params.items() if specs[p].ref is not None
                   for x in (v if isinstance(v, list) else [v]))

    def search(self, depth: int, known: set[str]) -> dict[str, Any]:
        """The report: how far it went, and the shortest move or flow that breaks an invariant not in `known`
        (one already reported)."""
        limit = self.left
        report: dict[str, Any] = {"states": 0, "commands": 0, "complete": True, "counterexample": None}
        objects = {data["id"]: (obj, copy.deepcopy(data)) for obj, data in self.h.world.fixtures}
        made = [f"new-{a.creates}" for a in self.d.actions.values() if a.creates is not None]
        try:
            for focus in [None] if self.joint else dict.fromkeys([*objects, *made]):
                self.focus = focus
                if self._from(objects, depth, known, report):
                    break
        except OutOfCommands:
            report["complete"] = False
        finally:
            self.empty()
        report["commands"] = limit - self.left
        return report

    def _from(self, objects: dict, depth: int, known: set[str], report: dict[str, Any]) -> bool:
        inv, start = self.broken(State(_freeze(objects), tuple((n, Run()) for n in sorted(self.d.operations))))
        if inv is not None:                # the world as declared: other checks report it
            return False
        seen, frontier = {start}, deque([(start, [])])
        report["states"] += 1
        while frontier:
            st, path = frontier.popleft()
            if len(path) >= depth:
                report["complete"] = False
                continue
            for move, nxt in self.moves(st):
                inv = self.guarded(move)
                if inv is None:
                    inv, nxt = self.broken(nxt)
                if inv is not None:
                    if inv in known:
                        continue
                    report["complete"] = False          # it stopped at the first, shortest one
                    report["counterexample"] = {"invariant": inv, "steps": path + [move]}
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    report["states"] += 1
                    frontier.append((nxt, path + [move]))
        return False

    def guarded(self, move: dict[str, Any]) -> str | None:
        """The invariant whose guard stopped this move, if one did."""
        why = move.get("guard")
        return None if why is None else next(
            (i.id for i in self.d.invariants if refusals.invariant(i.reason, i.check, self.d) == why), why)


def _combinations(values: dict[str, list[Any]]) -> list[dict[str, Any]]:
    """Every way to give the params, an optional one left out where its value is None."""
    return [{p: v for p, v in zip(values, combo) if v is not None} for combo in itertools.product(*values.values())]


def explore_wider(h: Harness, *, depth: int, known: set[str], max_commands: int = MAX_COMMANDS) -> dict[str, Any] | None:
    """None where no invariant can break, so there is nothing to search for."""
    return Wider(h, max_commands).search(depth, known) if h.d.invariants else None


__all__ = ["MAX_COMMANDS", "Wider", "explore_wider"]
