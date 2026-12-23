"""Where a declaration contradicts itself (the PoC rerun's seeded flaws G1 and G5).

A move whose preconditions hold but whose result an invariant refuses (`invariant-guard`) is safe:
the gate refuses it. But the declaration then says two things: the precondition says yes, the
invariant says no. The caller reads the invariant's sentence, not the rule they broke, and a
change that a rule should approve goes to a person instead. Such a move hides at a limit: a
proposal just past a cap, a step just past what is approved by rule.

So, from every instance of the small world, each action is taken with the params that sit at a
limit: read off the target (`fitted_params`) and carried from another action's check into the
action that sets what it reads (`carried_params`). From each resulting state, up to `DEPTH - 1`
more moves follow, with the same params. Every `invariant-guard` met on the way is reported once
per (action, invariant), with the path that reached it. Default-param paths are left to the rest
of the harness. The search is bounded by `MAX_ATTEMPTS`, never by time.
"""
from __future__ import annotations

import copy
import json
from typing import TYPE_CHECKING, Any

from ..semantics.interpreter import ObjectView
from ..semantics.model import ReferenceModel
from ..semantics.types import Command
from .fitparams import carried_params, fitted_params
from .world import Instance, default_params

if TYPE_CHECKING:
    from .run import Harness

DEPTH = 3
MAX_ATTEMPTS = 4000


def contradictions(h: Harness) -> list[dict[str, Any]]:
    d, w = h.d, h.world
    m = ReferenceModel(d, clock=h.clock, seed_world=False)
    for obj, data in w.fixtures:
        m.seed(obj, data)
    any_actor = next(iter(w.actors.values()), None)
    n = 0
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def env_at(name: str, data: dict[str, Any]) -> Any:
        a = d.actions[name]
        return m.interp._env(ObjectView(d, a.target, data, m.lookup), any_actor,
                             default_params(d, a, w.fixtures, h.clock))

    def variants(name: str, a: Any, data: dict[str, Any], limits_only: bool) -> list[dict[str, Any]]:
        base = default_params(d, a, w.fixtures, h.clock)
        view = ObjectView(d, a.target, data, m.lookup)
        more = fitted_params(a, lambda prm: m.interp._env(view, any_actor, prm), base) \
            + carried_params(d, a, data, base, env_at)
        return more if limits_only else [base, *more]

    def step(inst: Instance, path: tuple, limits_only: bool):
        nonlocal n
        for name, a in d.actions.items():
            if a.target != inst.obj or a.creates is not None:
                continue
            roles = {r if isinstance(r, str) else r.role for r in a.actor}
            for params in variants(name, a, inst.data, limits_only):
                for role, actor in w.actors.items():
                    if role not in roles:
                        continue
                    if n >= MAX_ATTEMPTS:
                        return
                    n += 1
                    clone = f"{inst.data['id']}~c{n}"
                    m.seed(inst.obj, {**copy.deepcopy(inst.data), "id": clone})
                    out = m.execute(Command(actor, name, clone, params))
                    move = (role, name, params)
                    if out.code == "invariant-guard":
                        found.setdefault((name, out.reason or ""), {
                            "action": name, "role": role, "params": params, "reason": out.reason,
                            "example": inst.id, "path": [f"{r} {x} {p}" for r, x, p in path + (move,)]})
                    elif out.ok and out.state is not None:
                        yield Instance(inst.obj, inst.id, {**out.state, "id": inst.data["id"]}), path + (move,)
                        break           # one role taking it with these params is enough

    def key(inst: Instance) -> str:
        return inst.obj + json.dumps({k: v for k, v in inst.data.items() if k not in ("id", "_observed")},
                                     sort_keys=True, default=str)

    seen = {key(i) for i in w.all_instances()}
    frontier = [(i, ()) for i in w.all_instances()]
    for depth in range(DEPTH):
        nxt = []
        for inst, path in frontier:
            for got, p in step(inst, path, limits_only=(depth == 0)):
                if key(got) not in seen:          # a state already reached is not searched again
                    seen.add(key(got))
                    nxt.append((got, p))
            if n >= MAX_ATTEMPTS:
                break
        frontier = nxt
    return list(found.values())


__all__ = ["DEPTH", "MAX_ATTEMPTS", "contradictions"]
