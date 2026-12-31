"""A second search, on the model alone, where the first found no break.

The first search (`joint.py`, `explore.py`) takes each action with one set of params and makes no
object. This one takes what the TLA+ export takes: every value it tries for a param (an optional one
also left out), every actor, and each creating action once, which makes `new-<Type>`. So a break that
TLC can find is one the harness can find where TLC is not configured.

It also reports a move that the gate's invariant guard stops, when everything before the guard let it
through, for an action, a step of an operation, a reaction or a timer, and the result would break the
invariant (`Joint.past_guard`). The declaration allows a move that its own invariant forbids.

Where a declaration is not joint, each object is searched alone first: a sum of the objects' states,
not a product. Where one object's rules read another, all are then searched together. The search is
bounded by depth and by the number of commands it takes and operations it starts, never by time, and
goes breadth-first: what it finds is a shortest one. `complete` is said only where nothing was left
out. The change check (`check/`) runs the first search alone.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
from collections import deque
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Iterator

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
        self.cut = False                           # moves of a state were left out: the commands ran out
        self.whole = True                          # every action and operation has a value to try for each param
        self.actors = {r: a for r, a in sorted(model_actors(self.d).items()) if not (self.joint and r == "system")}
        # One more person of a role is there to approve. An action that does not read who acts is the same by either.
        rules = str([x.model_dump() for x in self.d.rules.values()])
        self.takes = {n: [(r, x) for r, x in self.actors.items() if "~" not in r or a.approvals is not None
                          or re.search(r"\bactor\.", str(a.model_dump()) + rules)] for n, a in self.d.actions.items()}
        self.filled: tuple[Any, Any] | None = None
        ids = sorted({a.id for a in self.actors.values() if a.kind == "person"})
        self.values: dict[str, dict[str, list[Any]] | None] = {}
        self.op_values: dict[str, dict[str, list[Any]] | None] = {}
        for into, specs, how in ((self.values, self.d.actions, tried), (self.op_values, self.d.operations, tried_in_operation)):
            for name, spec in specs.items():
                try:
                    into[name] = how(self.d, spec, ids, self.joint)
                except Unsupported:                # no value to give a param: the first search tried what there is
                    into[name], self.whole = None, False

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
                for params in self._given(a.params, self.values[name], objects):
                    for role, actor in self.takes[name]:
                        if self.left <= 0:          # what was found so far is still looked at
                            self.cut = True
                            return out
                        o, after = self._do(st, actor, name, oid, copy.deepcopy(params), "w", f"{role} {name} {oid}")
                        move = {"actor": f"{actor.roles[0]} {actor.id}", "action": name, "target": oid, "from": frm, "outcome": "ok",
                                "handoffs": self.outbox, **({"params": params} if params else {})}
                        if o.get("status") == "ok":
                            out.append((move, replace(st, objects=_freeze(after))))
                        elif o.get("code") == "invariant-guard":
                            guard = self._guard(st, o, actor, name, oid, params)
                            if guard:
                                out.append(({**move, "outcome": "invariant-guard", **guard}, st))
                        elif o.get("status") == "pending" and self._alone(st, oid, name, params):
                            out.append(({**move, "outcome": "pending"}, self._approved(st, oid, name, role, params)))
        return out

    def _alone(self, st: State, oid: str, action: str, params: dict[str, Any]) -> bool:
        """Whether no other call waits for approvals on the object: completing one drops them all, so more would reach
        nothing new. Not where the number of moves counts (`within`)."""
        return any(i.within for i in self.d.invariants) or all(
            x[1] == action and json.loads(x[3]) == params for x in st.approved if x[0] == oid)

    def _op_params(self, op: Any, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        name, out = next(n for n, o in self.d.operations.items() if o is op), []
        for params in self._given(op.params, self.op_values[name], objects):
            if self.left <= 0:
                self.cut = True
                break
            self.left -= 1                         # a start makes a state: it counts as a command
            out.append(params)
        return out

    @staticmethod
    def _given(specs: dict[str, Any], values: dict[str, list[Any]] | None, objects: dict) -> Iterator[dict[str, Any]]:
        """Every way to give the params, one at a time (there can be very many): an optional one left out where its
        value is None, and a `ref` naming no object the search has not made yet."""
        if values is None:
            return
        there = {p: [v for v in vs if specs[p].ref is None or all(
            x in objects or not str(x).startswith("new-") for x in (v if isinstance(v, list) else [v]))] for p, vs in values.items()}
        for combo in itertools.product(*there.values()):
            yield {p: v for p, v in zip(there, combo) if v is not None}

    def _meet(self) -> bool:
        """Whether something declared reads one object from another: through a link, or by who points at it."""
        text = str({k: v for k, v in self.d.model_dump(by_alias=True).items() if k not in ("links", "world")})
        return "referrers(" in text or any(re.search(rf"\.{re.escape(n)}\b", text) for n in self.d.links)

    def search(self, depth: int, known: set[str]) -> dict[str, Any]:
        """The report: how far it went, and the shortest move or flow that breaks an invariant not in `known`
        (one already reported)."""
        limit = self.left
        report: dict[str, Any] = {"states": 0, "commands": 0, "complete": self.whole, "counterexample": None}
        objects = {data["id"]: (obj, copy.deepcopy(data)) for obj, data in self.h.world.fixtures}
        made = [f"new-{a.creates}" for a in self.d.actions.values() if a.creates is not None]
        try:
            for focus in [None] if self.joint else [*dict.fromkeys([*objects, *made]), *([None] if self._meet() else [])]:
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
        if inv is not None:                # the world as declared breaks it, before any move
            report["complete"] = False
            if inv in known:
                return False
            report["counterexample"] = {"invariant": inv, "steps": []}
            return True
        seen, frontier = {start}, deque([(start, [])])
        report["states"] += 1
        while frontier:
            st, path = frontier.popleft()
            if len(path) >= depth:
                report["complete"] = False
                continue
            for move, nxt in self.moves(st):
                inv = next((i for i in move.pop("guard", []) if i not in known), None)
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
            if self.cut:
                raise OutOfCommands
        return False


def explore_wider(h: Harness, *, depth: int, known: set[str], max_commands: int = MAX_COMMANDS) -> dict[str, Any] | None:
    """None where no invariant can break, so there is nothing to search for."""
    return Wider(h, max_commands).search(depth, known) if h.d.invariants else None


__all__ = ["MAX_COMMANDS", "Wider", "explore_wider"]
