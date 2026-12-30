"""The small world (ADR-0010 §3): grown from the expert's fixtures.

It holds at least one instance per reachable state, one actor per role, and a default value
for every param. States that no allowed transition reaches are reported, because they are
either dead or point to a missing transition.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..decl.models import Action, Domain, Param
from ..semantics.model import ReferenceModel
from ..semantics.types import Actor, Command

MAX_GROWTH_STEPS = 500     # BFS bound on instances explored: a small world, never an exhaustive one
MAX_GROWTH_ATTEMPTS = 50_000   # and on commands tried, with the params read off each target


@dataclass(frozen=True)
class Move:
    """One step of how an instance was reached, in domain terms."""
    role: str
    action: str
    params: dict[str, Any] = field(default_factory=dict, hash=False)


@dataclass
class Instance:
    obj: str
    id: str                      # the fixture id it descends from
    data: dict[str, Any]         # the state snapshot (including its own id)
    path: tuple[Move, ...] = ()  # how it was reached from the fixture

    def state_of(self, d: Domain) -> str | None:
        tr = d.transitions.get(self.obj)
        return None if tr is None else self.data.get(tr.field)


@dataclass
class SmallWorld:
    domain: Domain
    actors: dict[str, Actor]                                  # role → a person with that role
    fixtures: list[tuple[str, dict[str, Any]]]
    instances: dict[tuple[str, str | None], list[Instance]]   # (object type, state) → instances
    unreachable: dict[str, list[str]]                         # object type → matrix states never reached

    def in_state(self, obj: str, state: str | None) -> list[Instance]:
        return self.instances.get((obj, state), [])

    def all_instances(self) -> list[Instance]:
        return [i for xs in self.instances.values() for i in xs]


def world_actors(d: Domain) -> dict[str, Actor]:
    """One person per role: the first name the world declares for it, else `<role>-1`. If an
    action is for `external:kernel` (ADR-0028), the kernel is an actor too."""
    from ..kernel import KERNEL
    out = {}
    for role in d.roles:
        names = d.world.actors.get(role) or [f"{role}-1"]
        out[role] = Actor(names[0], "person", (role,))
    if any((r.role if hasattr(r, "role") else r) == KERNEL for a in d.actions.values() for r in a.actor):
        out[KERNEL] = Actor(KERNEL, "system", (KERNEL,))
    # An operation's worker, a timer, a reaction and a handoff act as `system` (ADR-0060 §2,
    # ADR-0061 §3): where an action names it, the cells it takes are tested too.
    if d.operations or any((r.role if hasattr(r, "role") else r) == "system"
                           for a in d.actions.values() for r in a.actor):
        out["system"] = Actor("system", "system", ("system",))
    return out


def default_params(d: Domain, action: Action, fixtures: list[tuple[str, dict[str, Any]]],
                   clock: Callable[[], datetime]) -> dict[str, Any]:
    """A valid value for every required param. Optional params are left out."""
    out: dict[str, Any] = {}
    for name, spec in action.params.items():
        if spec.optional:
            continue
        v = _value(spec, fixtures, clock)
        out[name] = [v] if spec.many else v
    return out


def _value(spec: Param, fixtures: list[tuple[str, dict[str, Any]]], clock: Callable[[], datetime]) -> Any:
    if spec.enum:
        return spec.enum[0]
    if spec.ref:
        return next((data["id"] for obj, data in fixtures if obj == spec.ref), f"{spec.ref}-example")
    return {"string": "example", "integer": 1, "number": 1.0, "boolean": True,
            "datetime": clock().isoformat()}[spec.type or "string"]


def fresh(d: Domain, obj: str, data: dict[str, Any], clock: Callable[[], datetime]) -> dict[str, Any]:
    """A world example's observed properties (ADR-0069 §3) as read just now: an example states the
    world as it is, so the harness starts from fresh reads and tries stale ones in their own cases."""
    from ..semantics.interpreter import OBSERVED_AT
    props = d.objects[obj].properties if obj in d.objects else {}
    seen = [k for k, p in props.items() if p.observed is not None]
    if not seen or OBSERVED_AT in data:
        return data
    return {**data, OBSERVED_AT: {k: clock().isoformat() for k in seen}}


def needs_own_world(d: Domain) -> bool:
    """Whether each case needs a world of its own, with its object in the place of the example it comes from. In a
    shared one the example is still there, and so are the objects of other cases:
    - a check asks for the referrers of an object other than its own (ADR-0077 §3);
    - a check goes out over a link and back to objects of its own type (`target.store.products`), which finds the
      example in the place of the case's object;
    - a reservation has a capacity: one case's claim would use up another's."""
    from ..expr import Call, Path, parse
    from ..expr.text import nodes
    checks = [(a.object_type, p.check) for a in d.actions.values() for p in a.preconditions]
    checks += [(a.object_type, w) for a in d.actions.values() for r in a.actor if (w := getattr(r, "where", None))]
    checks += [(r.on.split(".")[0], w) for r in d.rules.values() if (w := getattr(r.requires, "check", None))]
    checks += [(i.on, i.check) for i in d.invariants]

    def leaves_its_own(obj: str, src: str) -> bool:
        tree = list(nodes(parse(src)))
        if any(isinstance(n, Call) and n.name == "referrers" and len(n.args) == 2 for n in tree):
            return True
        links = [d.links[k] for n in tree if isinstance(n, Path) for k in n.attrs if k in d.links]
        back = [l for l in links if l.to == obj]
        return any(l.from_ != obj for l in back) or len(back) > 1
    return any(r.capacity is not None for r in d.reservations.values()) or any(leaves_its_own(o, src) for o, src in checks)


def in_place(world: list[tuple[str, dict[str, Any]]], obj: str, data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The world with this object in the place of the example with its id, or besides the examples."""
    if any(x["id"] == data["id"] for _, x in world):
        return [(o, data if x["id"] == data["id"] else x) for o, x in world]
    return [*world, (obj, data)]


class Bench:
    """Models to try one command on an instance at a time: on a copy of it in one shared world, or, where a copy
    would count twice (`needs_own_world`), on itself in a world of its own."""

    def __init__(self, d: Domain, clock: Callable[[], datetime], fixtures: list[tuple[str, dict[str, Any]]], tag: str):
        self.d, self.clock, self.fixtures, self.tag = d, clock, fixtures, tag
        self.own, self.n = needs_own_world(d), 0
        self.model, self._holds = self._fresh(fixtures), fixtures

    def _fresh(self, world: list[tuple[str, dict[str, Any]]]) -> ReferenceModel:
        m = ReferenceModel(self.d, clock=self.clock, seed_world=False)
        for obj, data in world:
            m.seed(obj, copy.deepcopy(data))
        return m

    def at(self, inst: Instance | None) -> ReferenceModel:
        """The model to read the instance's checks in."""
        if self.own:
            world = self.fixtures if inst is None else in_place(self.fixtures, inst.obj, inst.data)
            if self._holds != world:
                self.model, self._holds = self._fresh(world), world
        return self.model

    def run(self, actor: Actor, action: str, inst: Instance | None, params: dict[str, Any], new_id: str = "") -> Any:
        m, self.n = self.at(inst), self.n + 1
        oid = new_id
        if inst is not None:
            oid = inst.data["id"] if self.own else f"{inst.data['id']}~{self.tag}{self.n}"
            if not self.own:
                m.seed(inst.obj, {**copy.deepcopy(inst.data), "id": oid})
        out = m.execute(Command(actor, action, oid, params))
        if out.ok or out.status == "pending":
            self._holds = None
        return out


def grow_world(d: Domain, clock: Callable[[], datetime] | None = None) -> SmallWorld:
    clock = clock or (lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    actors = world_actors(d)
    fixtures = [(obj, fresh(d, obj, data, clock)) for obj, data in (next(iter(fx.items())) for fx in d.world.fixtures)]
    instances: dict[tuple[str, str | None], list[Instance]] = {}
    seen: set[tuple[str, str | None]] = set()
    frontier: list[Instance] = []

    def add(inst: Instance, always: bool = False) -> None:
        key = (inst.obj, inst.state_of(d))
        instances.setdefault(key, []).append(inst)
        if key not in seen or always:
            seen.add(key)
            frontier.append(inst)

    # Every example is explored, not one per stage: two examples in the same stage can differ
    # in what their preconditions allow (a refused and a successful deploy are both `done`).
    for obj, data in fixtures:
        add(Instance(obj, data["id"], copy.deepcopy(data)), always=True)

    bench = Bench(d, clock, fixtures, "g")            # every attempt starts afresh, so instances never interfere
    n = 0

    # Objects that only exist through a create action.
    for name, a in d.actions.items():
        if a.creates is None:
            continue
        for role, actor in actors.items():
            n += 1
            new_id = f"{a.creates}~new{n}"
            out = bench.run(actor, name, None, default_params(d, a, fixtures, clock), new_id)
            if out.ok and out.state is not None:
                add(Instance(a.creates, new_id, out.state, (Move(role, name, default_params(d, a, fixtures, clock)),)))
                break

    # What each explored instance lets some role do, per (object, state). A second instance in a
    # state already seen is explored too when it allows an action none before it did: a stage
    # reached only through a refused example (a proposal too big to approve) is otherwise never
    # left, and every cell past it goes untested while the harness passes.
    opened: dict[tuple[str, str | None], set[str]] = {}

    def attempts(inst: Instance):
        """Each action some role can take here: with the default params, and with params read off
        the target (`fitparams.py`), which reach what only a value at a limit reaches."""
        from ..semantics.interpreter import ObjectView
        from .fitparams import fitted_params
        for name, a in d.actions.items():
            if a.target != inst.obj:
                continue
            base = default_params(d, a, fixtures, clock)
            m = bench.at(inst)
            view = ObjectView(d, inst.obj, inst.data, m.lookup)
            for params in [base, *fitted_params(a, lambda prm, act=next(iter(actors.values())):
                                                m.interp._env(view, act, prm), base)]:
                for role, actor in actors.items():
                    out = bench.run(actor, name, inst, params)
                    if out.ok and out.state is not None:
                        yield name, role, params, out.state
                        break   # one role taking it with these params is enough

    explored = 0
    while frontier and explored < MAX_GROWTH_STEPS and bench.n < MAX_GROWTH_ATTEMPTS:
        explored += 1
        inst = frontier.pop(0)
        key = (inst.obj, inst.state_of(d))
        for name, role, params, state in list(attempts(inst)):
            opened.setdefault(key, set()).add(name)
            nxt = Instance(inst.obj, inst.id, {**state, "id": inst.data["id"]},
                           inst.path + (Move(role, name, params),))
            nkey = (inst.obj, nxt.state_of(d))
            if nkey not in seen:
                add(nxt)
            elif bench.n < MAX_GROWTH_ATTEMPTS:
                more = {a for a, *_ in attempts(nxt)} - opened.get(nkey, set())
                if more:
                    opened.setdefault(nkey, set()).update(more)
                    add(nxt, always=True)

    unreachable = {obj: [s for s in tr.matrix if (obj, s) not in seen] for obj, tr in d.transitions.items()}
    return SmallWorld(d, actors, fixtures, instances, {k: v for k, v in unreachable.items() if v})
