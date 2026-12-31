"""The joint model, explored breadth-first (ADR-0060 §3).

When a declaration has operations or cross invariants, its objects are explored together: one
state holds every object and every operation's run. A move is one of:
- an actor's action on an object (the `system` actor takes none on its own: it acts through
  operations, as their worker);
- starting an operation, with each value its params can take;
- the next step of a running run, with each outcome: `written`, `failed` (the write did not
  happen; tried again while `retries` allows), or `stopped` (written, then the worker stops);
- resuming a stopped run, when the operation allows it;
- delivering a queued reaction (ADR-0060 §4): a change that makes a reaction's `when` true queues
  its action for each object it reaches, and delivering one is a move of its own, so it can come
  late and in any order. A second delivery of the same one is not a move: its idempotency key
  makes it a no-op;
- firing a timer, once per entry of an object into its `in_state`. Time is abstract here: a timer
  may fire in any state where its object is in that state.

Cross invariants are checked in every settled state (no run running); `within: N` tolerates N
consecutive settled states that break one. The search is bounded by depth and by a number of
distinct states, never by time, and its first counterexample is a shortest one. Each explored
move can also run on an attached level, from the same state, and must give the same outcome.
"""

from __future__ import annotations

import copy
import itertools
import json
from collections import deque
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Callable

from ..decl.models import Domain
from ..expr import EvalError, evaluate, parse
from ..semantics.interpreter import Interpreter
from ..semantics.model import SYSTEM
from .surfaces import ModelSurface, Surface, compared

if TYPE_CHECKING:
    from .run import Harness

MAX_STATES = 20_000
WRITTEN, FAILED, STOPPED = "written", "failed", "stopped"
TAKEN = ("ok", WRITTEN, STOPPED, "delivered", "fired")          # the outcomes of a move whose action was taken


def is_joint(d: Domain) -> bool:
    """Operations, cross invariants and reservations relate objects: they are explored together."""
    return bool(d.operations) or bool(d.reservations) or any(i.scope == "cross" for i in d.invariants)


@dataclass(frozen=True)
class Run:
    status: str = "idle"        # idle | running | stopped | done | refused | failed
    step: int = 0               # the next step to take
    tries: int = 0              # failed tries of that step
    params: str = "{}"          # its params, as sorted JSON
    items: tuple[str, ...] = ()   # the items of a fan-out step already written (ADR-0066 §3)


@dataclass(frozen=True)
class State:
    objects: tuple[tuple[str, str, str], ...]     # (id, type, sorted JSON of the state)
    runs: tuple[tuple[str, Run], ...]
    lag: tuple[tuple[str, int], ...] = ()          # (invariant:object, consecutive broken states)
    pending: tuple[tuple[str, str], ...] = ()      # queued reactions: (reaction, object)
    fired: tuple[tuple[str, str], ...] = ()        # timers fired for the object's current entry
    approved: tuple[tuple[str, str, str, str], ...] = ()   # (object, action, role, params): approvals since it last changed

    def data(self) -> dict[str, tuple[str, dict[str, Any]]]:
        return {oid: (obj, json.loads(s)) for oid, obj, s in self.objects}

    def run(self, op: str) -> Run:
        return dict(self.runs)[op]

    def settled(self) -> bool:
        return all(r.status != "running" for _, r in self.runs)


def _freeze(objects: dict[str, tuple[str, dict[str, Any]]]) -> tuple[tuple[str, str, str], ...]:
    return tuple(sorted((oid, obj, json.dumps(st, sort_keys=True, default=str)) for oid, (obj, st) in objects.items()))


class Joint:
    def __init__(self, h: Harness, attached: Callable[..., Surface] | None = None):
        self.h, self.d, self.actors = h, h.d, h.world.actors
        self.attached = attached
        self.interp = Interpreter(self.d, h.clock)
        self.open: Domain | None = None
        self.parity: list[dict[str, Any]] = []
        self.outbox: list[dict[str, Any]] = []

    # -- surfaces from a state -------------------------------------------------------------------
    def _surface(self, st: State, factory: Callable[..., Surface] | None = None) -> Surface:
        s = factory(self.d, self.h.clock) if factory else ModelSurface(self.d, self.h.clock)
        for oid, (obj, data) in st.data().items():
            s.seed(obj, copy.deepcopy(data))
        self.set_up = True
        for n, (oid, action, role, params) in enumerate(st.approved):   # approvals recorded on the way here (ADR-0066 §2)
            if factory is None:
                s.approved(oid, st.data()[oid][0], self.actors[role], action, json.loads(params))
            elif s.do(self.actors[role], action, oid, json.loads(params), f"ja{n}").get("status") != "pending":
                self.set_up = False        # it takes commands alone, and would refuse this one now: nothing to compare
        return s

    def _do(self, st: State, actor: Any, action: str, target: str, params: dict[str, Any], key: str,
            label: str) -> tuple[dict[str, Any], dict[str, tuple[str, dict[str, Any]]]]:
        """Take one command from `st` on the model (and on the attached level, for parity). The
        handoffs the command writes to the outbox are kept, in `self.outbox`, for a composition's
        exploration (ADR-0061 §3); an object it creates is kept too."""
        s = self._surface(st)
        try:
            before = len(s.events(target) or []) if s.lookup(target) else 0
            o = s.do(actor, action, target, params, key)
            ids = {oid for oid, _, _ in st.objects} | {target}
            objects = {oid: s.lookup(oid) for oid in ids}
            evs = (s.events(target) or [])[before:] if o.get("status") == "ok" else []
            self.outbox = [dict(e.payload) for e in evs if e.kind == "outbox" and e.type == "HandoffRequested"]
        finally:
            s.close()
        if self.attached is not None:
            t = self._surface(st, self.attached)
            try:
                got = t.do(actor, action, target, params, key)
            finally:
                t.close()
            if self.set_up and compared(got, t.compares) != compared(o, t.compares) and len(self.parity) < 20:
                self.parity.append({"move": label, "model": o, "impl": got})
        return o, {k: v for k, v in objects.items() if v is not None}

    # -- moves -----------------------------------------------------------------------------------
    def moves(self, st: State) -> list[tuple[dict[str, Any], State]]:
        """Every move from `st`, each with the reactions it queues and the timers it re-arms."""
        return [(mv, self._reset_approvals(st, self._after_move(st, nxt), mv["target"] if mv.get("outcome") in TAKEN else None))
                for mv, nxt in self._moves(st)]

    @staticmethod
    def _reset_approvals(st: State, nxt: State, acted: str | None = None) -> State:
        """Any change to an object resets its approvals (ADR-0066 §2), and so does an action taken on it that leaves
        it as it was."""
        if not nxt.approved:
            return nxt
        before, after = st.data(), nxt.data()
        return replace(nxt, approved=tuple(x for x in nxt.approved if x[0] != acted and before.get(x[0]) == after.get(x[0])))

    def _after_move(self, st: State, nxt: State) -> State:
        if not self.d.reactions and not self.d.timers:
            return nxt
        before, after = st.data(), nxt.data()
        queued = set(nxt.pending)
        for oid, (obj, new) in after.items():
            old = before.get(oid, (obj, None))[1]
            if old == new:
                continue
            for rid, r in self.d.reactions.items():
                if r.on == obj and self._when(r, new, old, after) and not self._when(r, old, old, after):
                    queued |= {(rid, x) for x in self._reached(r, new, after)}
        fired = tuple(sorted((tid, oid) for tid, oid in nxt.fired
                             if oid in after and self._in_state(self.d.timers[tid], after[oid][1])))
        return replace(nxt, pending=tuple(sorted(queued)), fired=fired)

    def _in_state(self, t: Any, data: dict[str, Any]) -> bool:
        tr = self.d.transitions.get(t.on)
        return tr is not None and data.get(tr.field) == t.in_state

    def _views(self, objects: dict[str, tuple[str, dict[str, Any]]]):
        from ..semantics.interpreter import ObjectView
        lookup = lambda oid: objects.get(oid)                                   # noqa: E731
        self.interp.scan = lambda t: [(oid, s) for oid, (obj, s) in objects.items() if obj == t]
        return lambda obj, data: ObjectView(self.d, obj, data, lookup)

    def _when(self, r: Any, new: dict[str, Any] | None, old: dict[str, Any] | None, objects: dict) -> bool:
        if new is None:
            return False
        from ..expr import Env
        view = self._views(objects)
        nv, ov = view(r.on, new), (view(r.on, old) if old is not None else None)
        env = Env({"new": nv, "old": ov, "target": nv, "actor": None, "params": {}}, clock=self.h.clock,
                  functions={"referrers": self.interp._referrers(nv)})
        try:
            return evaluate(parse(r.when), env) is True
        except EvalError:
            return False                                       # fail closed: no reaction

    def _reached(self, r: Any, new: dict[str, Any], objects: dict) -> list[str]:
        import re
        view = self._views(objects)(r.on, new)
        m = re.fullmatch(r"""referrers\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)""", r.to.strip())
        if m:
            return sorted(v["id"] for v in self.interp._referrers(view)(m.group(1)))
        v = new.get(r.to.strip())
        return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]

    def _moves(self, st: State) -> list[tuple[dict[str, Any], State]]:
        d, objects = self.d, st.data()
        out = self._action_moves(st, objects)
        for op_name, op in sorted(d.operations.items()):
            run = st.run(op_name)
            if run.status == "idle":
                role = op.actor[0]
                for params in self._op_params(op, objects):
                    nxt = Run("running", 0, 0, json.dumps(params, sort_keys=True))
                    out.append(({"actor": f"{role} {self.h.world.actors[role].id}" if role in self.h.world.actors
                                 else role, "action": op_name, "operation": op_name, "target": "-",
                                 "params": params, "outcome": "started"}, self._with_run(st, op_name, nxt)))
            elif run.status == "running":
                out += self._advance(st, op_name, op, run, objects)
            elif run.status == "stopped" and op.resume:
                out.append(({"actor": "system", "action": op_name, "operation": op_name, "target": "-",
                             "outcome": "resumed"}, self._with_run(st, op_name, replace(run, status="running"))))
        for rid, oid in st.pending:                             # a queued reaction, delivered now
            r = d.reactions[rid]
            rest = tuple(x for x in st.pending if x != (rid, oid))
            o, after = self._do(st, SYSTEM, r.do, oid, {}, f"reaction:{rid}:{oid}", f"reaction {rid} {oid}")
            guard = self._guard(st, o, SYSTEM, r.do, oid, {})
            nxt = replace(st, pending=rest, objects=_freeze(after) if o.get("status") == "ok" else st.objects)
            out.append(({"actor": "system", "action": r.do, "target": oid, "reaction": rid, "handoffs": self.outbox,
                         "outcome": "delivered" if o.get("status") == "ok" else o.get("code") or o.get("status"),
                         **guard}, nxt))
        for tid, t in sorted(d.timers.items()):                 # a due timer, once per entry
            for oid, (obj, data) in sorted(objects.items()):
                if obj != t.on or not self._in_state(t, data) or (tid, oid) in st.fired:
                    continue
                o, after = self._do(st, SYSTEM, t.do, oid, {}, f"timer:{tid}:{oid}", f"timer {tid} {oid}")
                guard = self._guard(st, o, SYSTEM, t.do, oid, {})
                fired = tuple(sorted({*st.fired, (tid, oid)}))
                nxt = replace(st, fired=fired, objects=_freeze(after) if o.get("status") == "ok" else st.objects)
                out.append(({"actor": "system", "action": t.do, "target": oid, "timer": tid, "handoffs": self.outbox,
                             "outcome": "fired" if o.get("status") == "ok" else o.get("code") or o.get("status"),
                             **guard}, nxt))
        return out

    def _action_moves(self, st: State, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[tuple[dict[str, Any], State]]:
        d, out = self.d, []
        for oid, (obj, data) in sorted(objects.items()):
            tr = d.transitions.get(obj)       # an object with no matrix is acted on too (ADR-0066 §1)
            for name, a in d.actions.items():
                if a.target != obj or a.creates is not None:
                    continue
                for role, actor in sorted(self.h.world.actors.items()):
                    if actor.kind == "system" and role == "system":
                        continue        # the system acts only as an operation's worker
                    o, after = self._do(st, actor, name, oid, self.h.planner.params(a), "j",
                                        f"{role} {name} {oid}")
                    if o.get("status") == "ok":
                        out.append(({"actor": f"{role} {actor.id}", "action": name, "target": oid,
                                     "from": data.get(tr.field) if tr else None, "outcome": "ok",
                                     "handoffs": self.outbox},
                                    replace(st, objects=_freeze(after))))
                    elif o.get("status") == "pending":          # an approval: a move that changes no object
                        out.append(({"actor": f"{role} {actor.id}", "action": name, "target": oid,
                                     "from": data.get(tr.field) if tr else None, "outcome": "pending"},
                                    self._approved(st, oid, name, role, self.h.planner.params(a))))
        return out

    @staticmethod
    def _approved(st: State, oid: str, action: str, role: str, params: dict[str, Any]) -> State:
        """An approval counts for the params it was given with."""
        return replace(st, approved=tuple(sorted({*st.approved, (oid, action, role, json.dumps(params, sort_keys=True))})))

    def _guard(self, st: State, o: dict[str, Any], *command: Any) -> dict[str, Any]:
        """The invariants the move would break, where their guard is what stopped it."""
        broken = self.past_guard(st, *command) if o.get("code") == "invariant-guard" else []
        return {"guard": broken} if broken else {}

    def past_guard(self, st: State, actor: Any, action: str, target: str, params: dict[str, Any]) -> list[str]:
        """The aggregate invariants the result of a command breaks, had the guard not stopped it. None where a
        reservation, which the gate asks after the guard, refuses it too; and none where the result keeps them: the
        guard reads the object as it was, where an invariant leads back to it."""
        if self.open is None:              # the declaration with no guard; what waits for an approval is taken at once
            self.open = self.d.model_copy(update={
                "invariants": [i for i in self.d.invariants if i.scope != "aggregate"],
                "actions": {n: a.model_copy(update={"approvals": None}) for n, a in self.d.actions.items()}})
        s, objects = ModelSurface(self.open, self.h.clock), st.data()
        try:
            for oid, (obj, data) in objects.items():
                s.seed(obj, copy.deepcopy(data))
            if s.do(actor, action, target, copy.deepcopy(params), "past").get("status") != "ok":
                return []
            objects[target] = s.lookup(target)
        finally:
            s.close()
        return self._aggregate(objects)

    def _aggregate(self, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[str]:
        self.interp.scan = lambda t: [(oid, s) for oid, (obj, s) in objects.items() if obj == t]
        return list(dict.fromkeys(i.id for _, (obj, data) in sorted(objects.items())
                                  for i in self.interp.violated_invariants(obj, data, objects.get)))

    def _with_run(self, st: State, op: str, run: Run) -> State:
        return replace(st, runs=tuple((n, run if n == op else r) for n, r in st.runs))

    def _op_params(self, op: Any, objects: dict[str, tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        names, choices = [], []
        for p, spec in sorted(op.params.items()):
            if spec.optional:
                continue
            if spec.ref:
                vals = sorted(oid for oid, (obj, _) in objects.items() if obj == spec.ref)
            elif spec.enum:
                vals = list(spec.enum)
            else:
                from .world import _value
                vals = [_value(spec, self.h.world.fixtures, self.h.clock)]
            names.append(p)
            choices.append([[v] if spec.many else v for v in vals])
        return [dict(zip(names, combo)) for combo in itertools.product(*choices)]

    def _eval(self, src: str, params: dict[str, Any]) -> Any:
        return evaluate(parse(src), self.interp._env(None, SYSTEM, params))

    def _advance(self, st: State, op_name: str, op: Any, run: Run, objects: dict) -> list:
        from ..semantics.fanout import step_command, step_items
        params = json.loads(run.params)
        k = run.step
        step = op.steps[k]
        try:          # a fan-out step: the next item not yet written, read from the objects now (ADR-0066 §3)
            self._views(objects)
            items = step_items(self.d, self.interp, op, step, params, SYSTEM, lambda oid: objects.get(oid))
            if items is not None and "referrers(" in (step.for_each or ""):      # in the store's order: the world's objects
                # as declared, as the execution lists them. A kept list has its own.
                rank = {data["id"]: n for n, (_, data) in enumerate(self.h.world.fixtures)}
                items = sorted(items, key=lambda i: (rank.get(i, len(rank)), i))
            todo = None if items is None else [i for i in items if i not in run.items]
            if todo == []:                                          # every item written: the step is passed
                last_step = k + 1 == len(op.steps)
                nxt = Run("done" if last_step else "running", k + 1, 0, run.params)
                return [({"actor": "system", "action": step.do, "operation": op_name, "step": k + 1, "target": "-",
                          "outcome": WRITTEN}, self._with_run(st, op_name, nxt))]
            item = None if todo is None else todo[0]
            target, sparams = step_command(self.interp, step, params, SYSTEM, item)
        except EvalError as e:
            return [({"actor": "system", "action": step.do, "operation": op_name, "step": k + 1, "target": "?",
                      "outcome": f"error: {e}"}, self._with_run(st, op_name, replace(run, status="refused")))]
        more = todo is not None and len(todo) > 1                  # items of this step left after this one
        last = k + 1 == len(op.steps) and not more
        tr = self.d.transitions.get(self.d.actions[step.do].object_type)
        frm = (objects.get(target, (None, {}))[1] or {}).get(tr.field) if tr else None
        base = {"actor": "system", "action": step.do, "operation": op_name, "step": k + 1, "target": target,
                "from": frm}
        out = []
        if item is not None:
            base["item"] = item
        o, after = self._do(st, SYSTEM, step.do, target, sparams, f"op:{op_name}:{k}", f"{op_name} step {k + 1}")
        if o.get("status") == "ok":
            base["handoffs"] = self.outbox
            if more:                                               # the same step, the next item
                done = Run("running", k, 0, run.params, (*run.items, item))
            else:
                done = Run("done", k + 1, 0, run.params) if last else Run("running", k + 1, 0, run.params)
            out.append(({**base, "outcome": WRITTEN}, replace(self._with_run(st, op_name, done), objects=_freeze(after))))
            if not last:
                stopped = replace(done, status="stopped")
                out.append(({**base, "outcome": STOPPED},
                            replace(self._with_run(st, op_name, stopped), objects=_freeze(after))))
        else:
            out.append(({**base, "outcome": o.get("code") or o.get("status"),
                          **self._guard(st, o, SYSTEM, step.do, target, sparams)},
                        self._with_run(st, op_name, replace(run, status="refused"))))
        tries = run.tries + 1
        failed = replace(run, tries=tries) if tries <= op.retries else replace(run, status="failed", tries=tries)
        out.append(({**base, "outcome": FAILED}, self._with_run(st, op_name, failed)))
        return out

    # -- invariants ------------------------------------------------------------------------------
    def broken(self, st: State) -> tuple[str | None, State]:
        """The invariant a state breaks (beyond its `within`), and the state with its lag counters."""
        objects = st.data()
        lookup = lambda oid: objects.get(oid)                                   # noqa: E731
        self.interp.scan = lambda t: [(oid, s) for oid, (obj, s) in objects.items() if obj == t]
        bad = self._aggregate(objects)
        if bad:
            return bad[0], st
        if not st.settled():
            return None, st
        lag = dict(st.lag)
        for inv in self.d.invariants:
            if inv.scope != "cross":
                continue
            for oid, (obj, data) in sorted(objects.items()):
                if obj != inv.on:
                    continue
                key = f"{inv.id}:{oid}"
                if inv in self.interp.violated_invariants(obj, data, lookup, scope="cross"):
                    lag[key] = lag.get(key, 0) + 1
                    if lag[key] > (inv.within or 0):
                        return inv.id, st
                else:
                    lag.pop(key, None)
        return None, replace(st, lag=tuple(sorted(lag.items())))

    # -- the search --------------------------------------------------------------------------------
    def explore(self, depth: int, max_states: int = MAX_STATES) -> dict[str, Any]:
        objects = {data["id"]: (obj, copy.deepcopy(data)) for obj, data in self.h.world.fixtures}
        start = State(_freeze(objects), tuple((n, Run()) for n in sorted(self.d.operations)))
        inv, start = self.broken(start)
        report = {"mode": "joint", "depth": depth, "max_states": max_states, "states": 1,
                  "complete": True, "counterexample": None}
        if inv:
            report["counterexample"] = {"invariant": inv, "steps": []}
            return report
        seen = {start}
        frontier = deque([(start, [])])
        while frontier:
            st, path = frontier.popleft()
            if len(path) >= depth:
                report["complete"] = False if self.moves(st) else report["complete"]
                continue
            for step, nxt in self.moves(st):
                inv, nxt = self.broken(nxt)
                if inv:
                    report["states"] = len(seen) + 1
                    report["complete"] = False          # it stopped at the first, shortest one
                    report["counterexample"] = {"invariant": inv, "steps": path + [step]}
                    return report
                if nxt in seen:
                    continue
                if len(seen) >= max_states:
                    from ..gaps import record
                    record("left-out", "explore:max-states")      # the explorer's own limit (ADR-0063 §1)
                    report["complete"] = False
                    report["states"] = len(seen)
                    return report
                seen.add(nxt)
                frontier.append((nxt, path + [step]))
        report["states"] = len(seen)
        return report


def explore_joint(h: Harness, *, depth: int, max_states: int = MAX_STATES,
                  attached: Callable[..., Surface] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the report's `exploration`, parity differences on the attached level)."""
    j = Joint(h, attached)
    return j.explore(depth, max_states), j.parity


__all__ = ["MAX_STATES", "explore_joint", "is_joint"]
