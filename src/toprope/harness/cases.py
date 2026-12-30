"""Test cases generated from the declaration (ADR-0010 §4).

Expected outcomes come from the declared matrix, actor rules and preconditions, read
directly here, not from the interpreter's decision. So the cell tests also check the oracle
against the declaration it interprets. Only actor-rule `where` conditions and expressions
are evaluated through the interpreter's expression evaluator.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from ..decl.models import Action, ActorRule, ByRole, Deny, Domain, Target
from ..expr import Call, Compare, Literal, parse, paths_read
from ..expr.text import nodes, rewrite
from ..semantics import refusals
from ..semantics.interpreter import Interpreter
from ..semantics.types import Actor, Command, Grant
from .world import Instance, SmallWorld, default_params, needs_own_world

MATRIX_CODES = {"matrix", "not-applicable", "undecided"}


def agent_of(person: Actor) -> Actor:
    """The harness's agent for a person: the same roles, acting on the person's behalf."""
    return Actor(f"{person.id}~agent", "agent", person.roles)


def agent_grant(action: str) -> Grant:
    return Grant("harness", frozenset({action}))


@dataclass
class Case:
    id: str
    kind: str                         # cell | precondition | boundary | create | rule-agent
    obj: str
    state: str | None
    action: str
    role: str
    instance: Instance | None         # None: not runnable (a coverage gap)
    params: dict[str, Any] = field(default_factory=dict)
    expect: dict[str, Any] = field(default_factory=dict)
    gap: str | None = None
    agent: bool = False               # taken by an agent on behalf of the role's person (rule cases)
    actor: Actor | None = None        # who takes it, when not the role's actor (a second approver)
    prelude: tuple[tuple[Actor, str, dict[str, Any]], ...] = ()   # (actor, action, params) taken first
    alone: bool = False               # run without copies of the objects that link to the instance
    without: frozenset[str] = frozenset()                     # examples its own world leaves out
    extra: tuple[tuple[str, dict[str, Any]], ...] = ()        # objects its own world has besides them


def raw_cell(d: Domain, obj: str, state: str, action: str, role: str) -> Any:
    """The declared cell for one role: a target state, Deny, "n/a" or "undecided". An object with no
    matrix has one cell per action, which admits it and moves nothing: None (ADR-0066 §1)."""
    if obj not in d.transitions:
        return None
    c = d.transitions[obj].matrix.get(state, {}).get(action, "undecided")
    if isinstance(c, ByRole):
        c = c.by_role.get(role, "n/a")
    return c.to if isinstance(c, Target) else c


def undecided_cells(d: Domain, world: Any) -> list[str]:
    """Every cell (object.state.action) that is undecided for some role, a missing cell or row
    included: the interpreter treats those as undecided (docs/semantics.md step 5)."""
    return sorted({f"{obj}.{st}.{a}" for obj, tr in d.transitions.items() for st in tr.matrix
                   for a, act in d.actions.items() if act.target == obj and act.creates is None
                   for role in world.actors if raw_cell(d, obj, st, a, role) == "undecided"})


def approval_expectation(spec: Any, roles: tuple[str, ...]) -> str:
    """What one call, with no approvals before it, gets from `approvals` (ADR-0066 §2), read from
    the declaration: "ok" if it completes them alone, "denied" if it counts for nothing, else
    "pending"."""
    counts = spec.count is not None and spec.from_role in roles
    each = next((r for r in spec.from_each or [] if r in roles), None)
    if not counts and each is None:
        return "denied"
    done_count = spec.count is None or (counts and spec.count == 1)
    done_each = not spec.from_each or (len(spec.from_each) == 1 and each is not None)
    return "ok" if done_count and done_each else "pending"


def cell_expectation(d: Domain, obj: str, state: str, action: str, role: str, c: Any) -> dict[str, Any]:
    """What a cell gives a person with one role: the interpreter's reason, with its fix, for a
    cell that refuses."""
    if c == "n/a":
        return {"status": "denied", "code": "not-applicable",
                "reason": refusals.not_applicable(d, obj, state, action, [(role,)])}
    if c == "undecided":
        return {"status": "denied", "code": "undecided", "reason": refusals.undecided(obj, state, action)}
    if isinstance(c, Deny):
        return {"status": "denied", "code": "matrix",
                "reason": refusals.matrix_denied(d, obj, state, action, c.deny, [(role,)])}
    return {"status": "ok", "to": c}


class Planner:
    def __init__(self, world: SmallWorld, clock: Callable[[], datetime]):
        self.w, self.d = world, world.domain
        self.interp = Interpreter(self.d, clock)
        self.interp.own_first = needs_own_world(self.d)
        self.limits_not_reached: dict[str, str] = {}      # "<action>.<precondition>" -> the side not found (ADR-0077 §4)
        self._fixtures = {data["id"]: (obj, data) for obj, data in world.fixtures}
        # `referrers()` in a precondition reads the world's objects, as the model it runs on does.
        # An object the harness grew is not among them, but is in its own case's world.
        self._case: tuple[str, dict[str, Any]] | None = None
        self._without: frozenset[str] = frozenset()
        self._extra: tuple[tuple[str, dict[str, Any]], ...] = ()
        self.capacity_not_reached: dict[str, int] = {}    # a reservation -> its capacity, where no case comes to it
        self.interp.scan = lambda obj: [(data["id"], data) for o, data in [*self._objects(), *self._grown()] if o == obj]

    def lookup(self, oid: str):
        return None if oid in self._without else self._fixtures.get(oid) or next(
            ((o, data) for o, data in self._extra if data["id"] == oid), None)

    def _objects(self) -> list[tuple[str, dict[str, Any]]]:
        return [*(x for x in self.w.fixtures if x[1]["id"] not in self._without), *self._extra]

    @contextmanager
    def world(self, without: frozenset[str] = frozenset(), extra: tuple[tuple[str, dict[str, Any]], ...] = ()) -> Iterator[None]:
        """Plan in the world of a case that leaves some examples out, or has more objects."""
        was, (self._without, self._extra) = (self._without, self._extra), (without, extra)
        try:
            yield
        finally:
            self._without, self._extra = was

    def breaks(self, obj: str, data: dict[str, Any]) -> list[Any]:
        """The invariants the object breaks, in the world its case runs in."""
        return self.interp.violated_invariants(obj, data, self._look(obj, data))

    def _grown(self) -> list[tuple[str, dict[str, Any]]]:
        return [self._case] if self._case and self._case[1].get("id") not in self._fixtures else []

    def _view(self, obj: str, data: dict[str, Any]) -> Any:
        """A case's object as the checks read it; where each case has a world of its own, it is in the place of
        its example there, also when another object leads to it."""
        from ..semantics.interpreter import ObjectView
        return ObjectView(self.d, obj, data, self._look(obj, data))

    def _look(self, obj: str, data: dict[str, Any]) -> Callable[[str], Any]:
        own = data.get("id") if self.interp.own_first else None
        self._case = (obj, data) if own is not None else None
        return self.lookup if own is None else lambda oid: (obj, data) if oid == own else self.lookup(oid)

    def params(self, a: Action) -> dict[str, Any]:
        return default_params(self.d, a, self.w.fixtures, self.interp.clock)

    def fitted(self, a: Action, inst: Instance, role: str, base: dict[str, Any]) -> list[dict[str, Any]]:
        """Params read off this target, for preconditions the default params cannot meet."""
        from ..semantics.interpreter import ObjectView
        from .fitparams import fitted_params
        view = self._view(a.object_type, inst.data)
        return fitted_params(a, lambda prm: self.interp._env(view, self.w.actors[role], prm), base)

    def rule_refusing(self, name: str, a: Action, role: str, inst: Instance | None,
                      agent: bool = False, params: dict[str, Any] | None = None) -> str | None:
        """The outcome rule (ADR-0048) that refuses this actor here, if any: checked after the
        cell and before the preconditions, as the interpreter does."""
        from ..decl.rules import covering, meets
        from ..expr import EvalError, evaluate
        from ..semantics.interpreter import ObjectView
        person = self.w.actors[role]
        actor = agent_of(person) if agent else person
        tr = self.d.transitions.get(a.object_type)
        frm = inst.data.get(tr.field) if (tr is not None and inst is not None and a.target) else None
        view = self._view(a.object_type, (inst.data if inst else {}))

        prm = self.params(a) if params is None else params

        def check(src: str) -> bool:
            try:
                return evaluate(parse(src), self.interp._env(view, actor, prm, principal=person)) is True
            except EvalError:
                return False
        return next((rid for rid, r in covering(self.d, name, frm)
                     if not meets(r, actor.kind, actor.roles, person.roles, check)), None)

    def actor_ok(self, name: str, a: Action, role: str, inst: Instance | None, rules: bool = True,
                 params: dict[str, Any] | None = None) -> bool:
        actor = self.w.actors[role]
        if a.requires == "human" and actor.kind != "person":
            return False
        if rules and self.rule_refusing(name, a, role, inst, params=params):
            return False
        plain = [r for r in a.actor if isinstance(r, str)]
        if role in plain:
            return True
        rules = [r for r in a.actor if isinstance(r, ActorRule) and r.role == role]
        if not rules:
            return False
        # A relation (`where`) depends on the object: evaluated with the expression evaluator.
        from ..semantics.interpreter import ObjectView
        view = self._view(a.object_type, (inst.data if inst else {}))
        return self.interp.actor_allowed(a, Command(actor, name, inst.data["id"] if inst else "new",
                                                     self.params(a) if params is None else params), view)[0]

    def first_failing(self, a: Action, inst_data: dict[str, Any], role: str,
                      params: dict[str, Any] | None = None, agent: bool = False) -> str | None:
        """The id of the first precondition that does not hold, or None."""
        from ..expr import EvalError, evaluate
        from ..semantics.interpreter import ObjectView
        view = self._view(a.object_type, inst_data)
        params = self.params(a) if params is None else params
        for pre in a.preconditions:
            try:
                ok = evaluate(parse(pre.check), self._env(view, self.w.actors[role], params, agent)) is True
            except EvalError:
                ok = False
            if not ok:
                return pre.id
        return None

    def _env(self, view: Any, person: Actor, params: dict[str, Any], agent: bool = False) -> Any:
        return self.interp._env(view, agent_of(person), params, principal=person) if agent \
            else self.interp._env(view, person, params)

    def refusing(self, name: str, a: Action, role: str, inst: Instance | None, params: dict[str, Any]) -> str | None:
        """What refuses these params once the cell admits the action: the outcome rule, else the first precondition."""
        return self.rule_refusing(name, a, role, inst, params=params) \
            or self.first_failing(a, inst.data if inst else {}, role, params)

    def passes(self, name: str, a: Action, role: str, inst: Instance, params: dict[str, Any]) -> bool:
        return self.actor_ok(name, a, role, inst, rules=False, params=params) \
            and self.refusing(name, a, role, inst, params) is None

    # -- case generation -----------------------------------------------------------------
    def cases(self) -> list[Case]:
        out: list[Case] = []
        for name, a in self.d.actions.items():
            if a.creates is not None:
                out += self._create_cases(name, a)
            elif a.target is not None:           # with a matrix or not: every action is run (ADR-0066 §1)
                out += self._cell_cases(name, a)
                out += self._rule_agent_cases(name, a)
                out += self._param_cases(name, a)
                out += self._admit_cases(name, a)
                out += self._precondition_cases(name, a)
                out += self._boundary_cases(name, a)
                out += self._limit_cases(name, a)
                out += self._stale_cases(name, a)
        return self._with_reservations(self._with_approvals(self._with_stages(out)))

    def _stale_cases(self, name: str, a: Action) -> list[Case]:
        """For each observed property the action's checks read (ADR-0069 §3), the first instance
        the action would take, with that property never recorded: refused `stale`."""
        from ..semantics.interpreter import OBSERVED_AT
        obj = a.object_type
        props = self.d.objects[obj].properties
        checks = [pre.check for pre in a.preconditions]
        read = {x.attrs[0] for c in checks for x in paths_read(parse(c)) if x.root == "target" and x.attrs}
        out = []
        for prop in sorted(p for p in read if props.get(p) is not None and props[p].observed is not None):
            cid = f"stale:{name}.{prop}"
            found = next(((st, role, inst) for st in self._states(obj) for role in self.w.actors
                          if self._cell(obj, st, name, role)["status"] == "ok"
                          for inst in self.w.in_state(obj, st) if self.actor_ok(name, a, role, inst)), None)
            if found is None:
                out.append(Case(cid, "stale", obj, None, name, "", None, gap="no-instance"))
                continue
            st, role, inst = found
            seen = {k: v for k, v in (inst.data.get(OBSERVED_AT) or {}).items() if k != prop}
            data = {**inst.data, OBSERVED_AT: seen}
            out.append(Case(cid, "stale", obj, st, name, role, Instance(inst.obj, inst.id, data, inst.path),
                            self.params(a), {"status": "denied", "code": "stale"}))
            out += self._aged_cases(name, a, prop, found)
        return out

    def _aged_cases(self, name: str, a: Action, prop: str, found: tuple[str, str, Instance]) -> list[Case]:
        """The same property read a minute before and a minute after it stops holding (gap 4 of
        umbrella `rerun-findings`): a host or level that counts the age another way (in whole hours,
        from another clock) is caught at the bound. Just after: refused `stale`. Just before: the
        outcome the cell gives, on an instance where every check passes, if there is one."""
        from datetime import timedelta

        from ..semantics.interpreter import OBSERVED_AT
        obj, now = a.object_type, self.interp.clock()
        holds = self.d.objects[obj].properties[prop].observed.fresh_for.seconds()

        def aged(inst: Instance, seconds: float) -> Instance:
            stamps = {**(inst.data.get(OBSERVED_AT) or {}), prop: (now - timedelta(seconds=seconds)).isoformat()}
            return Instance(inst.obj, inst.id, {**inst.data, OBSERVED_AT: stamps}, inst.path)

        st, role, inst = found
        out = [Case(f"stale:{name}.{prop}:just-after", "stale", obj, st, name, role, aged(inst, holds + 60),
                    self.params(a), {"status": "denied", "code": "stale"})]
        for st in self._states(obj):
            for role in self.w.actors:
                cell = self._cell(obj, st, name, role)
                if cell["status"] != "ok":
                    continue
                for inst in self.w.in_state(obj, st):
                    for params in [self.params(a), *self.fitted(a, inst, role, self.params(a))]:
                        if self.passes(name, a, role, inst, params):
                            return out + [Case(f"stale:{name}.{prop}:just-before", "stale", obj, st, name, role,
                                               aged(inst, holds - 60), params, cell)]
        return out

    # -- reservations (ADR-0062 §2) ----------------------------------------------------------------
    def _with_reservations(self, cases: list[Case]) -> list[Case]:
        """A case expected to succeed is refused (`reservation`) where the world's objects hold a
        reservation against it: its action is a `blocks` action and something holds its target, or
        it would claim a key that is already at `capacity`. The world's objects that link to an
        instance are copied with each case, or the case has a world of its own, so the holders read
        here are the ones the case meets."""
        if not self.d.reservations:
            return cases
        extra = self._capacity_cases([c for c in cases if c.expect.get("status") == "ok" and not c.prelude])
        for c in cases:
            why = self._reservation_refuses(c) if c.expect.get("status") == "ok" else None
            if why is not None:
                ok, c.expect = c.expect, {"status": "denied", "code": "reservation"}
                # Blocked: the same instance with nothing holding it, where its checks still pass, tests the cell.
                inst = c.instance
                if why != "blocks":
                    continue
                check = lambda c=c: self._refused(c)
                free = replace(c, id=f"unheld:{c.id}", expect=ok, alone=True)
                if self.interp.own_first:           # a world of its own, without the objects that hold it
                    oid = inst.data["id"]
                    free = replace(free, alone=False, without=frozenset(
                        x for r in self.d.reservations.values() if c.action in r.blocks for x in self._holders(r, oid, but=oid)))
                    with self.world(free.without):
                        if check() is None and self._reservation_refuses(free) is None:
                            extra.append(free)
                elif self._alone(inst.data["id"], check) is None:
                    extra.append(free)
        return cases + extra

    def _capacity_cases(self, cases: list[Case], most: int = 20) -> list[Case]:
        """For each reservation, an action that claims its key with one place left, and with none: in worlds of
        their own, where copies of the object it claims for hold the other places. A level that allows fewer or
        more is caught there. One no case comes to is kept in `capacity_not_reached`."""
        out = []
        for rid, r in self.d.reservations.items():
            if r.capacity is None:
                continue
            for c in cases if r.capacity <= most else ():
                if c.obj != r.on or (key := self._claims(r, c)) is None:
                    continue
                oid, after = c.instance.data["id"] if c.instance else None, self._after(c)
                full = [(c.obj, {**after, "id": f"{oid or c.obj}~held{k}"}) for k in range(r.capacity)]
                without = frozenset(self._holders(r, key, but=oid))
                free, taken = (replace(c, id=f"capacity:{rid}@{n}", kind="boundary", without=without, extra=tuple(full[:n]))
                               for n in (r.capacity - 1, r.capacity))
                if self._stands(free, r, key) == "free" and self._stands(taken, r, key) == "taken":
                    out += [free, replace(taken, expect={"status": "denied", "code": "reservation"})]
                    break
            else:
                self.capacity_not_reached[rid] = r.capacity
        return out

    def _refused(self, c: Case) -> str | None:
        """What refuses the case, but for its cell, approvals and reservations, in the world planned in now."""
        a = self.d.actions[c.action]
        if not self.actor_ok(c.action, a, c.role, c.instance, rules=False, params=c.params):
            return "actor"
        return self.rule_refusing(c.action, a, c.role, c.instance, agent=c.agent, params=c.params) \
            or self.first_failing(a, c.instance.data if c.instance else {}, c.role, c.params, c.agent)

    def _stands(self, c: Case, r: Any, key: Any) -> str | None:
        """"free" or "taken" where only the reservation decides the case in its own world: the copies hold the key,
        and the case's other checks and its invariants pass. Else None."""
        with self.world(c.without, c.extra):
            if (len(self._holders(r, key, but=c.instance.data["id"] if c.instance else None)) != len(c.extra)
                    or self._refused(c) is not None
                    or self.breaks(c.obj, {"id": f"{c.obj}~new", **self._after(c)})):
                return None
            return "free" if self._reservation_refuses(c) is None else "taken"

    def _alone(self, oid: str, check: Callable[[], Any]) -> Any:
        """`check()` with the world's objects that link to `oid` left out of `referrers()`."""
        links = [n for n, l in self.d.links.items()]
        scan = self.interp.scan
        self.interp.scan = lambda obj: [(i, data) for i, data in scan(obj)
                                        if not any(data.get(k) == oid or (isinstance(data.get(k), list) and oid in data[k])
                                                   for k in links)]
        try:
            return check()
        finally:
            self.interp.scan = scan

    def _key(self, r: Any, obj: str, data: dict[str, Any]) -> Any:
        from ..expr import EvalError, evaluate
        from ..semantics.interpreter import ObjectView
        try:
            v = evaluate(parse(r.key), self.interp._env(ObjectView(self.d, obj, data, self.lookup), None, {}))
        except EvalError:
            return None
        if hasattr(v, "get") and not isinstance(v, str):          # a linked object: the key is its id, as the model reads it
            v = v.get("id")
        return v if isinstance(v, str) and v else None

    def _holders(self, r: Any, key: Any, but: str | None = None) -> list[str]:
        tr = self.d.transitions.get(r.on)
        return [data["id"] for o, data in self._objects() if o == r.on and data["id"] != but and tr is not None
                and data.get(tr.field) in r.while_in and self._key(r, o, data) == key]

    def _reservation_refuses(self, c: Case) -> str | None:
        """"blocks" or "capacity" when a reservation refuses the case, else None."""
        oid = c.instance.data["id"] if c.instance else None
        for r in self.d.reservations.values():
            if oid is not None and c.action in r.blocks and self._holders(r, oid):
                return "blocks"
            if r.on != c.obj or r.on not in self.d.transitions or r.capacity is None:
                continue
            key = self._claims(r, c)
            if key is not None and len(self._holders(r, key, but=oid)) >= r.capacity:
                return "capacity"
        return None

    def _claims(self, r: Any, c: Case) -> Any:
        """The key the case would claim for its object, which it does not hold already, or None."""
        tr = self.d.transitions.get(r.on)

        def held(data: dict[str, Any] | None) -> Any:
            return self._key(r, c.obj, data) if data is not None and data.get(tr.field) in r.while_in else None
        if tr is None or (key := held(self._after(c))) is None:
            return None
        return key if key != held(c.instance.data if c.instance else None) else None

    def _after(self, c: Case) -> dict[str, Any]:
        """The object as the case's action leaves it: what it is made with, its new stage, then its effects."""
        from ..expr import EvalError, evaluate
        a, tr = self.d.actions[c.action], self.d.transitions.get(c.obj)
        was = c.instance.data if c.instance else {}
        own = set(self.d.objects[c.obj].properties) | {n for n, l in self.d.links.items() if l.from_ == c.obj}
        out = {**was, **({k: v for k, v in c.params.items() if k in own} if a.creates else {})}
        if tr is not None and c.expect.get("to"):
            out[tr.field] = c.expect["to"]
        view = self._view(c.obj, was)
        for key, v in ((k, v) for e in a.effects for k, v in (e.set or {}).items()):
            if isinstance(v, str):
                try:
                    v = evaluate(parse(v), self._env(view, c.actor or self.w.actors[c.role], c.params, c.agent))
                except EvalError:                           # the gate refuses the action
                    continue
                if isinstance(v, datetime):
                    v = v.isoformat()
            out[key.split(".", 1)[-1]] = v
        return out

    def _with_stages(self, cases: list[Case]) -> list[Case]:
        """Where an effect sets the stage, the case expects that stage, not the matrix's."""
        for c in cases:
            tr = self.d.transitions.get(c.obj)
            if tr is not None and c.expect.get("status") == "ok" and any(
                    k.split(".", 1)[-1] == tr.field for e in self.d.actions[c.action].effects for k in (e.set or {})):
                c.expect = {**c.expect, "to": self._after(c).get(tr.field)}
        return cases

    # -- approvals (ADR-0066 §2) -------------------------------------------------------------------
    def _with_approvals(self, cases: list[Case]) -> list[Case]:
        """A case of an action with approvals that one call does not complete expects `pending`
        (or `denied: approvals`, where the role counts for nothing). Each state where the action is
        allowed also gets the sequence: the approvals in turn, the last applying it; a second
        approval by the same person; and a change to the object in between, which resets them."""
        ok_cells: dict[tuple[str, str | None, str], Case] = {}
        for c in cases:
            if c.kind == "cell" and c.expect.get("status") == "ok" and not c.gap:
                ok_cells[(c.action, c.state, c.role)] = c
        extra: list[Case] = []
        done: set[tuple[str, str | None]] = set()
        for c in cases:
            spec = self.d.actions[c.action].approvals
            if spec is None or c.expect.get("status") != "ok":
                continue
            ok_expect = c.expect
            got = approval_expectation(spec, self.w.actors[c.role].roles)
            if got != "ok":
                c.expect = {"status": got, "code": "approvals"}
            if c.kind == "cell" and got == "pending" and (c.action, c.state) not in done:
                done.add((c.action, c.state))
                extra += self._approval_sequence(c, ok_expect, ok_cells)
        return cases + extra

    def _approvers(self, spec: Any) -> list[Actor] | None:
        """People who complete `spec` together: `count` people with `from_role` (the world's actor,
        then copies of it), and the world's actor of each other role in `from_each`."""
        out: list[Actor] = []
        if spec.count is not None:
            base = self.w.actors.get(spec.from_role)
            if base is None:
                return None
            out += [base] + [Actor(f"{base.id}~{k}", base.kind, base.roles, base.attrs) for k in range(1, spec.count)]
        for r in spec.from_each or []:
            if spec.count is not None and r == spec.from_role:
                continue
            if r not in self.w.actors:
                return None
            out.append(self.w.actors[r])
        return out if len({a.id for a in out}) == len(out) else None

    def _approval_sequence(self, c: Case, ok_expect: dict[str, Any], ok_cells: dict) -> list[Case]:
        spec = self.d.actions[c.action].approvals
        people = self._approvers(spec)
        if not people or len(people) < 2 or any((c.action, c.state, p.roles[0]) not in ok_cells for p in people):
            return []
        at = f"{c.obj}.{c.state}.{c.action}"
        first = [(p, c.action, c.params) for p in people[:-1]]
        last = people[-1]
        out = [Case(f"approve:{at}", "approval", c.obj, c.state, c.action, last.roles[0], c.instance, c.params,
                    ok_expect, actor=last, prelude=tuple(first)),
               Case(f"approve-twice:{at}", "approval", c.obj, c.state, c.action, people[0].roles[0], c.instance,
                    c.params, {"status": "denied", "code": "approvals"}, actor=people[0], prelude=tuple(first[:1]))]
        # A change in between: another action allowed here that leaves the object in this state.
        tr = self.d.transitions.get(c.obj)
        change = next((o for (act, st, _), o in ok_cells.items() if st == c.state and act != c.action
                       and self.d.actions[act].approvals is None and o.instance is not None
                       and o.instance.data.get("id") == c.instance.data.get("id")
                       and (tr is None or o.expect.get("to") in (None, c.state))), None)
        if change is not None:
            out.append(Case(f"approve-reset:{at}", "approval", c.obj, c.state, c.action, last.roles[0], c.instance,
                            c.params, {"status": "pending", "code": "approvals"}, actor=last,
                            prelude=(*first, (self.w.actors[change.role], change.action, change.params))))
        return out

    def _cell_cases(self, name: str, a: Action) -> list[Case]:
        out = []
        obj = a.object_type
        for state in self._states(obj):
            insts = self.w.in_state(obj, state)
            for role in self.w.actors:
                cid = f"cell:{obj}.{state}.{name}.{role}"
                if not insts:
                    out.append(Case(cid, "cell", obj, state, name, role, None, gap="no-instance-in-state"))
                    continue
                # Prefer an instance where every precondition holds, so the cell itself is tested.
                inst = next((i for i in insts if self.first_failing(a, i.data, role) is None), insts[0])
                if not self.actor_ok(name, a, role, inst, rules=False):
                    expect = {"status": "denied", "code": "actor"}
                else:
                    expect = self._cell(obj, state, name, role)
                    if expect["status"] == "ok" and (rule := self.rule_refusing(name, a, role, inst)):
                        expect = {"status": "denied", "code": rule}
                    elif expect["status"] == "ok" and (pre := self.first_failing(a, inst.data, role)):
                        expect = {"status": "denied", "code": pre}
                out.append(Case(cid, "cell", obj, state, name, role, inst, self.params(a), expect))
        return out

    def _states(self, obj: str) -> list[str | None]:
        """The matrix's states, or one state, None, for an object with no matrix (ADR-0066 §1)."""
        tr = self.d.transitions.get(obj)
        return list(tr.matrix) if tr is not None else [None]

    def _cell(self, obj: str, state: str | None, name: str, role: str) -> dict[str, Any]:
        """What the cell gives one role; an object with no matrix admits every action."""
        if obj not in self.d.transitions:
            return {"status": "ok"}
        return cell_expectation(self.d, obj, state, name, role, raw_cell(self.d, obj, state, name, role))

    def _admit_cases(self, name: str, a: Action) -> list[Case]:
        """Where the default params fail a precondition, one case per role and state with params that pass
        them all, so the action's effects are checked (ADR-0066 §1). Params read off the target are
        tried first (`fitparams.py`: a param compared with what the target holds). A string param is tried with
        the declaration's role names, the world's strings and the actors' ids, one param at a
        time; else one property of the target is set to such a value, where every invariant still
        holds. Finding none adds nothing."""
        out = []
        obj = a.object_type
        base = self.params(a)
        strings = [(p, s) for p, s in a.params.items() if s.ref is None and not s.enum and (s.type or "string") == "string"
                   and not s.many]
        tr = self.d.transitions.get(obj)
        props = [(k, v) for k, v in self.d.objects[obj].properties.items() if not (tr and k == tr.field)]
        if not a.preconditions:
            return out
        for role in self.w.actors:
            for state in self._states(obj):    # once per cell: each state's cell is taken
                done = False
                cell = self._cell(obj, state, name, role)
                if cell["status"] != "ok":
                    continue
                for inst in self.w.in_state(obj, state):
                    if done or not self.actor_ok(name, a, role, inst, rules=False) or self.passes(name, a, role, inst, base):
                        continue
                    for fit in self.fitted(a, inst, role, base):    # params read off the target
                        if self.passes(name, a, role, inst, fit):
                            tag = ",".join(f"{k}={v}" for k, v in fit.items() if base.get(k) != v)
                            out.append(Case(f"admit:{obj}.{state}.{name}.{role}@{inst.data['id']}:{tag}", "param",
                                            obj, state, name, role, inst, fit, cell))
                            done = True
                            break
                    for p, spec in ([] if done else strings):
                        hit = next((v for v in self._candidates(spec) if v != base.get(p)
                                    and self.passes(name, a, role, inst, {**base, p: v})), None)
                        if hit is not None:
                            out.append(Case(f"admit:{obj}.{state}.{name}.{role}@{inst.data['id']}:{p}={hit}", "param",
                                            obj, state, name, role, inst, {**base, p: hit}, cell))
                            done = True
                            break
                    for k, spec in ([] if done else props):    # or one property of the object, keeping every invariant
                        for v in self._candidates(spec):
                            data = {**inst.data, k: v}
                            if v == inst.data.get(k) or not self.passes(name, a, role, Instance(inst.obj, inst.id, data, inst.path), base) \
                                    or self.breaks(obj, data):
                                continue
                            out.append(Case(f"admit:{obj}.{state}.{name}.{role}@{inst.data['id']}:{k}={v}", "param", obj,
                                            state, name, role, Instance(inst.obj, inst.id, data, inst.path), base, cell))
                            done = True
                            break
                        if done:
                            break
        return out

    def _rule_agent_cases(self, name: str, a: Action) -> list[Case]:
        """Each cell an outcome rule covers, where the role's person may act, taken instead by an
        agent on the person's behalf with a grant for the action (ADR-0048 §2). The agent is
        refused by `requires: human` on the action (`actor`), else by the first rule it does not
        meet, else it is allowed as the person is. Roles whose actor rules name a relation are
        skipped: the relation reads the person's id, which the agent does not have."""
        from ..decl.rules import covering
        out = []
        obj = a.object_type
        if any(isinstance(r, ActorRule) and r.where for r in a.actor):
            return out
        for state in self._states(obj):
            if not covering(self.d, name, state):
                continue
            for role in self.w.actors:
                if self.w.actors[role].kind != "person":
                    continue
                insts = [i for i in self.w.in_state(obj, state) if self.first_failing(a, i.data, role) is None]
                if not insts or not self.actor_ok(name, a, role, insts[0]):
                    continue
                expect = self._cell(obj, state, name, role)
                if expect["status"] != "ok":
                    continue
                if a.requires == "human":
                    expect = {"status": "denied", "code": "actor"}
                elif why := self.rule_refusing(name, a, role, insts[0], agent=True) \
                        or self.first_failing(a, insts[0].data, role, agent=True):
                    expect = {"status": "denied", "code": why}
                out.append(Case(f"rule-agent:{obj}.{state}.{name}.{role}", "rule-agent", obj, state, name, role,
                                insts[0], self.params(a), expect, agent=True))
        return out

    def _param_cases(self, name: str, a: Action) -> list[Case]:
        """Each allowed cell, on every instance in its state, with one param set to another value of
        a finite type (boolean, enum, integer). A cell test takes the default params only, so a
        move that breaks an invariant only with another value went unseen: TLC found two, a
        failing kernel reply on an approved commit or a deployed request (ADR-0043). Expected
        outcomes come from the declaration, as for cells; an invariant guard is a finding."""
        out = []
        obj = a.object_type
        base = self.params(a)
        finite = [(p, s) for p, s in a.params.items() if not s.optional and s.ref is None
                  and (s.enum or s.type in ("boolean", "integer"))]
        if not finite:
            return out
        wheres = any(_reads_params(getattr(r, "where", None)) for r in a.actor)
        for state in self._states(obj):
            for role in self.w.actors:
                cell = self._cell(obj, state, name, role)
                if cell["status"] != "ok":
                    continue
                for k, inst in enumerate(self.w.in_state(obj, state)):
                    # What refuses the default params without reading one refuses every value: its cell shows that.
                    if not self.actor_ok(name, a, role, inst, rules=False) and not wheres:
                        continue
                    ruled_out = self.rule_refusing(name, a, role, inst, params=base)
                    if ruled_out and not _reads_params(getattr(self.d.rules[ruled_out].requires, "check", None)):
                        continue
                    for p, spec in finite:
                        for v in self._candidates(spec):
                            v = [v] if spec.many else v
                            if v == base[p]:
                                continue
                            params = {**base, p: v}
                            why = self.refusing(name, a, role, inst, params) \
                                if self.actor_ok(name, a, role, inst, rules=False, params=params) else "actor"
                            expect = {"status": "denied", "code": why} if why else cell
                            out.append(Case(f"param:{obj}.{state}.{name}.{role}@{inst.data['id']}:{p}={v}", "param",
                                            obj, state, name, role, inst, params, expect))
        return out

    def _precondition_cases(self, name: str, a: Action) -> list[Case]:
        """Boundary cases: an instance on which exactly this precondition is the first to fail.
        When no world instance is one, a boundary is made from one: a single property or param
        the precondition reads is set to another value of its type (or an actor's id), keeping
        every invariant. Without it, a skipped precondition would go unseen (harness mutants)."""
        out = []
        obj = a.object_type
        for pre in a.preconditions:
            found = self._boundary(name, a, pre)
            cid = f"precondition:{name}.{pre.id}"
            if found is None:
                out.append(Case(cid, "precondition", obj, None, name, "", None, gap="no-boundary-instance"))
            else:
                state, role, inst, params = found
                out.append(Case(cid, "precondition", obj, state, name, role, inst, params,
                                {"status": "denied", "code": pre.id}))
        return out

    def _boundary(self, name: str, a: Action, pre: Any):
        obj = a.object_type
        for state in self._states(obj):
            for role in self.w.actors:
                if self._cell(obj, state, name, role)["status"] != "ok":
                    continue
                for inst in self.w.in_state(obj, state):
                    for data, params in self._variants(a, pre, inst.data):
                        cand = inst if data is inst.data else Instance(inst.obj, inst.id, data, inst.path)
                        if (self.actor_ok(name, a, role, cand, params=params) and self.first_failing(a, data, role, params) == pre.id
                                and not self.breaks(obj, data)):
                            return state, role, cand, params
        return None

    def _variants(self, a: Action, pre: Any, data: dict[str, Any]):
        """The instance as it is, then each one-field change to what the precondition reads."""
        params = self.params(a)
        yield data, params
        props = self.d.objects[a.object_type].properties
        tr = self.d.transitions.get(a.object_type)
        for p in paths_read(parse(pre.check)):
            if not p.attrs:
                continue
            attr = p.attrs[0]
            if p.root == "target" and attr in props and not (tr and attr == tr.field):
                for v in self._candidates(props[attr]):
                    if v != data.get(attr):
                        yield {**data, attr: v}, params
            elif p.root == "params" and attr in a.params and not a.params[attr].ref:
                for v in self._candidates(a.params[attr]):
                    if v != params.get(attr):
                        yield data, {**params, attr: [v] if a.params[attr].many else v}

    def _candidates(self, spec: Any) -> list[Any]:
        from .mechanical import DATES, INTS, NUMS, STRS
        if spec.enum:
            return list(spec.enum)
        return {"integer": list(INTS) + [1000, 10000], "number": list(NUMS) + [1000.0, 10000.0],
                "boolean": [True, False], "datetime": list(DATES),
                "string": list(STRS) + sorted({x.id for x in self.w.actors.values()}) + self._names()}[spec.type or "string"]

    def _names(self) -> list[str]:
        """The declaration's role names and the strings its world holds, as candidate values: a
        precondition comparing a param with a role or a stored string can then hold (ADR-0066 §1)."""
        found = set(self.d.roles)
        for _obj, data in self.w.fixtures:
            found |= {v for k, v in data.items() if isinstance(v, str) and k != "id"}
        return sorted(found)

    def _boundary_cases(self, name: str, a: Action) -> list[Case]:
        """At a precondition's number threshold, the value that just passes and the one that just
        fails (ADR-0061 §1): for `target.x <= 7`, x = 7 and x = 8. Only a comparison of one target
        property or param with a number literal has one threshold. Each starts from an instance
        where the cell admits the action and the other preconditions hold, changes only that value
        and keeps every invariant; with none, nothing is added (the precondition case remains)."""
        out = []
        obj = a.object_type
        props = self.d.objects[obj].properties
        for pre in a.preconditions:
            found = _threshold(pre.check)
            if found is None:
                continue
            root, attr, op, c = found
            spec = props.get(attr) if root == "target" else a.params.get(attr)
            if spec is None or spec.type not in ("integer", "number") or getattr(spec, "many", False) \
                    or getattr(spec, "ref", None):
                continue
            passing, failing = _sides(op, c)
            for value, side in ((passing, "passes"), (failing, "fails")):
                if spec.type == "integer" and value != int(value):
                    continue
                v = int(value) if spec.type == "integer" else float(value)
                case = self._at(name, a, pre, root, attr, v)
                if case is not None:
                    state, role, inst, params, expect = case
                    out.append(Case(f"boundary:{name}.{pre.id}@{v}", "boundary", obj, state, name, role, inst,
                                    params, expect))
        return out

    def _limit_cases(self, name: str, a: Action) -> list[Case]:
        """Where a precondition compares a sum (ADR-0077 §4): a number param at the last value the comparison
        admits and at the next one, on the first instance where the comparison decides the action. A level
        that adds up otherwise is caught there. A limit with no example of both sides is kept in
        `limits_not_reached`: a pass says nothing about it."""
        out = []
        for pre in a.preconditions:
            tree = parse(pre.check)
            limits = [n for n in nodes(tree) if isinstance(n, Compare)
                      and any(isinstance(x, Call) and x.name == "sum" for x in nodes(n))]
            if not limits:
                continue
            sides: dict[bool, Case] = {}
            for at_limit in (True, False):          # what the world happens to hold, only where no param finds the limit
                for failing, case in self._around(name, a, pre, tree, limits, at_limit):
                    sides.setdefault(not failing, case)
                    if len(sides) == 2:
                        break
                if len(sides) == 2:
                    break
            out += sides.values()
            if len(sides) < 2:
                self.limits_not_reached[f"{name}.{pre.id}"] = (
                    "neither side" if not sides else "nothing it refuses" if True in sides else "nothing it allows")
        return out

    def _around(self, name: str, a: Action, pre: Any, tree: Any, limits: list[Any], at_limit: bool) -> Iterator[tuple[bool, Case]]:
        """Cases that one of `limits` decides, and whether each is refused: with a param either side of where
        the comparison changes, or (not `at_limit`) with the default params."""
        from ..expr import EvalError, evaluate
        from ..semantics.interpreter import ObjectView
        from .fitparams import HIGH, _flip, _typed
        obj, base = a.object_type, self.params(a)
        numbers = [(p, s) for p, s in a.params.items() if s.type in ("integer", "number") and not s.many and not s.ref]
        for state in self._states(obj):
            for role in self.w.actors:
                cell = self._cell(obj, state, name, role)
                if cell["status"] != "ok":
                    continue
                for inst in self.w.in_state(obj, state):
                    view = self._view(obj, inst.data)

                    def at(node: Any, prm: dict[str, Any], view: Any = view, role: str = role) -> Any:
                        return evaluate(node, self.interp._env(view, self.w.actors[role], prm))
                    tries = [] if at_limit else [base]
                    for limit, (p, spec), way in ((n, x, w) for n in limits for x in numbers for w in (1, -1)) if at_limit else ():
                        t = _flip(lambda v, p=p, limit=limit, way=way: at(limit, {**base, p: way * v}), 0, HIGH)
                        tries += [] if t is None else [{**base, p: _typed(spec, way * v)} for v in (t - 1, t)]
                    for params in tries:
                        if not self._decides(tree, limits, lambda n, params=params: at(n, params)) \
                                or not self.actor_ok(name, a, role, inst, params=params):
                            continue
                        failing = self.first_failing(a, inst.data, role, params)
                        if failing in (None, pre.id):
                            tag = ",".join(f"{k}={v}" for k, v in params.items() if at_limit and base.get(k) != v)
                            yield failing is not None, Case(
                                f"limit:{name}.{pre.id}@{inst.data['id']}:{tag}", "boundary", obj, state, name, role, inst,
                                params, cell if failing is None else {"status": "denied", "code": pre.id})

    @staticmethod
    def _decides(tree: Any, limits: list[Any], at: Any) -> bool:
        """Whether the check would come out otherwise if one of the comparisons did: not when another part of
        it, such as `params.change <= 0`, settles it alone."""
        from ..expr import EvalError
        for limit in limits:
            try:
                yes, no = (at(rewrite(tree, lambda n, v=v, limit=limit: Literal(v) if n == limit else n)) for v in (True, False))
            except EvalError:
                continue
            if yes != no:
                return True
        return False

    def _at(self, name: str, a: Action, pre: Any, root: str, attr: str, v: Any):
        obj = a.object_type
        others = [p for p in a.preconditions if p is not pre]
        for state in self._states(obj):
            for role in self.w.actors:
                cell = self._cell(obj, state, name, role)
                if cell["status"] != "ok":
                    continue
                for inst in self.w.in_state(obj, state):
                    params = self.params(a)
                    data = inst.data
                    if root == "target":
                        data = {**inst.data, attr: v}
                    else:
                        params = {**params, attr: v}
                    cand = Instance(inst.obj, inst.id, data, inst.path)
                    if not self.actor_ok(name, a, role, cand, params=params) or self.breaks(obj, data):
                        continue
                    failing = self.first_failing(a, data, role, params)
                    if failing is not None and failing != pre.id:
                        continue                  # another precondition decides it: not this boundary
                    if any(self.first_failing(_only(a, p), data, role, params) for p in others):
                        continue
                    expect = cell if failing is None else {"status": "denied", "code": pre.id}
                    return state, role, cand, params, expect
        return None

    def _create_cases(self, name: str, a: Action) -> list[Case]:
        out = []
        obj = a.creates
        tr = self.d.transitions.get(obj)
        for role in self.w.actors:
            cid = f"create:{name}.{role}"
            if not self.actor_ok(name, a, role, None, rules=False):
                expect: dict[str, Any] = {"status": "denied", "code": "actor"}
            elif why := self.refusing(name, a, role, None, self.params(a)):
                expect = {"status": "denied", "code": why}
            else:
                expect = {"status": "ok", "to": tr.initial if tr else None}
            out.append(Case(cid, "create", obj, None, name, role, None, self.params(a), expect))
        return out


def _reads_params(src: str | None) -> bool:
    return src is not None and any(p.root == "params" for p in paths_read(parse(src)))


_OPS = {"<=", "<", ">=", ">", "=="}
_FLIP = {"<=": ">=", "<": ">", ">=": "<=", ">": "<", "==": "=="}


def _threshold(check: str):
    """(root, attr, op, number) for `target.x OP n` or `params.x OP n` (either way round)."""
    from ..expr.ast import Compare, Literal, Neg, Path
    try:
        n = parse(check)
    except Exception:
        return None
    if not isinstance(n, Compare) or n.op not in _OPS:
        return None
    def num(x):
        if isinstance(x, Literal) and isinstance(x.value, (int, float)) and not isinstance(x.value, bool):
            return x.value
        if isinstance(x, Neg) and isinstance(x.operand, Literal) and isinstance(x.operand.value, (int, float)):
            return -x.operand.value
        return None
    def path(x):
        return (x.root, x.attrs[0]) if isinstance(x, Path) and x.root in ("target", "params") and len(x.attrs) == 1 else None
    if path(n.left) and num(n.right) is not None:
        return (*path(n.left), n.op, num(n.right))
    if path(n.right) and num(n.left) is not None:
        return (*path(n.right), _FLIP[n.op], num(n.left))
    return None


def _sides(op: str, c: float) -> tuple[float, float]:
    """(the value that just passes, the one that just fails), a step of 1 apart."""
    return {"<=": (c, c + 1), "<": (c - 1, c), ">=": (c, c - 1), ">": (c + 1, c), "==": (c, c + 1)}[op]


def _only(a: Action, pre: Any) -> Action:
    return a.model_copy(update={"preconditions": [pre]})


def matches(expect: dict[str, Any], obs: dict[str, Any], d: Domain, obj: str) -> bool:
    if obs.get("status") != expect["status"]:
        return False
    if expect["status"] == "ok":
        tr = d.transitions.get(obj)
        return tr is None or expect.get("to") is None or (obs.get("state") or {}).get(tr.field) == expect["to"]
    if obs.get("code") != expect["code"]:
        return False
    return "reason" not in expect or obs.get("reason") == expect["reason"]
