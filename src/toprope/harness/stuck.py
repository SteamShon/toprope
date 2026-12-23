"""Objects nobody can move: a state that is not final, reached from the examples, where every
person's every action is refused.

A state is final when its matrix row refuses every action (`deny` or `n/a`): the declaration says
the object stops there. Any other state should let someone act. When no role may, the object is
stuck. Example: a step that is taken only "under the thresholds", and another taken only "over
them", with neither allowing a third case the declaration forgot.

- **What is judged:** each object of the small world (the examples and what the harness reaches
  from them), with the gate's own `action_options`. A check that reads `params` is left to the
  call, so a step that needs the right params is not counted as refused.
- **What is not judged:**
  - a state an action by `system`, a kernel service or a handoff may still move. The harness
    does not know when those come;
  - a refusal by a check that reads other objects (a link, `referrers()`, a rule over them). It
    can lift when those objects move, as a recall closes once every store has pulled the lot.
- **Undecided cells:** an action refused only because its cell is `undecided` is named, since
  deciding it is one way out.
"""

from __future__ import annotations

from typing import Any

from ..decl.models import Deny, Domain, Target
from ..semantics.interpreter import Interpreter
from .world import SmallWorld


def _final(d: Domain, obj: str, state: str | None) -> bool:
    tr = d.transitions.get(obj)
    if tr is None:
        return True                                          # no stages: nothing to move through
    row = tr.matrix.get(state) or {}
    return all(isinstance(c, Deny) or c == "n/a" for c in row.values())


def _outside(d: Domain, obj: str) -> bool:
    """Whether something other than a person may act on this type: the worker, a service, a peer."""
    return any(a.target == obj and any(isinstance(r, str) and (r == "system" or ":" in r) for r in a.actor)
               for a in d.actions.values())


def _next(cell: Any) -> str | None:
    """The state a matrix cell leads to, for a plain cell."""
    to = cell.to if isinstance(cell, Target) else cell
    return to if isinstance(to, str) and to not in ("n/a", "undecided") else None


def _leaving(d: Domain, obj: str, state: str | None) -> list[str]:
    """The actions whose cell here leads to another state."""
    row = d.transitions[obj].matrix.get(state) or {}
    return [name for name, cell in row.items() if _next(cell) not in (None, state)]


def _outside_leaves(d: Domain, obj: str, state: str | None) -> bool:
    """Whether something other than a person may take this object out of `state`: an action the
    worker, a service or a peer may take, whose cell here leads to another state."""
    return any(any(isinstance(r, str) and (r == "system" or ":" in r) for r in d.actions[name].actor)
               for name in _leaving(d, obj, state))


def _held_elsewhere(d: Domain, obj: str, codes: set[str]) -> bool:
    """Whether a refusal met while trying to leave reads another object: a precondition over a
    link, or an invariant or reservation over several objects. It may lift when they move."""
    cross = {i.id for i in d.invariants if i.scope == "cross"} | set(getattr(d, "reservations", {}) or {})
    return bool(codes & cross) or any(_elsewhere(d, obj, a, c) for a in d.actions for c in codes
                                      if any(p.id == c for p in d.actions[a].preconditions))


def _elsewhere(d: Domain, obj: str, action: str, code: str) -> bool:
    """Whether the check that refused `action` reads another object, so it can change without
    anyone acting on this one."""
    from ..tla.tlc import reads
    a = d.actions[action]
    checks = [p.check for p in a.preconditions if p.id == code]
    if not checks and d.rules:
        checks = [r.requires.check for rid, r in d.rules.items()
                  if rid == code and getattr(r.requires, "check", None)]
    return any(reads(d, obj, c) - {obj} for c in checks)


def stuck(d: Domain, world: SmallWorld, interp: Interpreter, lookup: Any) -> list[dict[str, Any]]:
    """Each (object type, state) where an example is stuck, once, with the gate's refusals."""
    out, seen = [], set()
    for inst in world.all_instances():
        state = inst.state_of(d)
        key = (inst.obj, state)
        if key in seen or _final(d, inst.obj, state) or _outside(d, inst.obj):
            continue
        refused: dict[str, tuple[str, str]] = {}
        moves = False
        for role, actor in world.actors.items():
            if actor.kind != "person":
                continue
            for name, why in interp.action_options(inst.obj, inst.data, actor, lookup).items():
                if why is None:
                    moves = True
                    break
                if why[0] != "actor":
                    refused.setdefault(name, why)
                if _elsewhere(d, inst.obj, name, why[0]):
                    moves = True                         # it may lift when another object moves
                    break
            if moves:
                break
        if moves:
            continue
        seen.add(key)
        undecided = sorted(n for n, (code, _) in refused.items() if code == "undecided")
        out.append({"object": inst.obj, "state": state, "example": inst.id,
                    "path": [f"{m.role} {m.action}" for m in inst.path],
                    "refused": {n: f"{code}: {why}" for n, (code, why) in sorted(refused.items())},
                    "undecided": undecided})
    return out


MAX_DEPTH = 3     # moves within a state before giving up on leaving it


def _leaves(d: Domain, model: Any, inst: Any, roles: dict[str, Any],
            codes: set[str] | None = None) -> list[str] | None:
    """The moves, by these roles only, that take this object out of its state, or None. Moves that
    keep it in the state but change it (an agreement recorded) are followed, up to `MAX_DEPTH`.
    Params are the defaults and those read off the target (`fitparams.py`)."""
    import copy

    from ..semantics.interpreter import ObjectView
    from ..types import Command
    from .fitparams import fitted_params
    from .world import default_params
    state0 = inst.state_of(d)
    tr = d.transitions[inst.obj]
    frontier = [(inst.data, [])]
    seen = [inst.data]
    n = 0
    while frontier:
        data, path = frontier.pop(0)
        if len(path) >= MAX_DEPTH:
            continue
        for name, a in d.actions.items():
            if a.target != inst.obj or a.creates:
                continue
            base = default_params(d, a, [], model.clock)
            for role, actor in roles.items():
                view = ObjectView(d, inst.obj, data, model.lookup)
                for prm in [base, *fitted_params(a, lambda x: model.interp._env(view, actor, x), base)]:
                    n += 1
                    clone = f"{inst.id}~w{n}"
                    model.seed(inst.obj, {**copy.deepcopy(data), "id": clone})
                    out = model.execute(Command(actor, name, clone, prm))
                    if not out.ok or out.state is None:
                        if codes is not None and out.code:
                            codes.add(out.code)
                        continue
                    nxt = {**out.state, "id": inst.data["id"]}
                    step = f"{role} {name}"
                    if nxt.get(tr.field) != state0:
                        return path + [step]
                    if nxt not in seen:
                        seen.append(nxt)
                        frontier.append((nxt, path + [step]))
                    break
    return None


def waits_on(d: Domain, world: SmallWorld, fresh: Any) -> list[dict[str, Any]]:
    """For each state that is not final, using people's moves only: whether some sequence takes the
    object out (actions that keep it in place are no way out), and whether it needs several roles
    of which none can end it alone.

    A state a timer leaves is skipped: the timer ends it. So is the matrix's initial state: an
    object at rest waits on nobody. Each search starts from a fresh model (`fresh()`): a trial move
    can change a linked object. "No way out" is judged as `stuck` judges, skipping a type
    something other than a person may move and a refusal that reads another object. "Waits on
    several roles" counts people only: a `system` action (a drift recorded) is no one's decision."""
    people = {r: a for r, a in world.actors.items() if a.kind == "person"}
    out, seen = [], set()
    for inst in world.all_instances():
        state = inst.state_of(d)
        key = (inst.obj, state)
        if key in seen or _final(d, inst.obj, state) or inst.obj not in d.transitions:
            continue
        if any(t.on == inst.obj and t.in_state == state for t in d.timers.values()):
            continue
        if state == d.transitions[inst.obj].initial:        # an object at rest waits on nobody
            continue
        if not _leaving(d, inst.obj, state):                # no cell leads out: final in effect
            continue
        if any(d.actions[a].approvals is not None for a in _leaving(d, inst.obj, state)):
            continue                     # several people approve; the small world has one per role
        codes: set[str] = set()
        way = _leaves(d, fresh(), inst, people, codes)
        if way is None:
            # As `stuck` judges: something other than a person may still move it, or a refusal
            # may lift when another object moves.
            if _outside_leaves(d, inst.obj, state) or _held_elsewhere(d, inst.obj, codes):
                continue
            seen.add(key)
            out.append({"kind": "stuck", "object": inst.obj, "state": state, "example": inst.id,
                        "path": [f"{m.role} {m.action}" for m in inst.path]})
            continue
        # Every role without which it cannot leave; flagged when none of them can end it alone:
        # each can then hold it forever by not acting. A single approver who may also refuse is not.
        needed = [r for r in people if _leaves(d, fresh(), inst, {k: a for k, a in people.items() if k != r}) is None]
        if needed and not any(_leaves(d, fresh(), inst, {r: people[r]}) for r in needed):
            seen.add(key)
            out.append({"kind": "waits-on", "object": inst.obj, "state": state, "example": inst.id,
                        "roles": needed, "way": way})
    return out


def waits_in_words(w: dict[str, Any]) -> str:
    if w["kind"] == "stuck":
        return (f"A {w['object']} in {w['state']}, like {w['example']}, cannot leave it: people may act on "
                f"it, but only actions that keep it in {w['state']}. Fix: if it is meant to stay there, refuse "
                "every action in this stage so it is final; otherwise let some role take it on.")
    who = " and ".join(w["roles"])
    every = "both" if len(w["roles"]) == 2 else "all"
    return (f"A {w['object']} in {w['state']}, like {w['example']}, leaves {w['state']} only when {who} {every} act "
            f"({' → '.join(w['way'])}); none of them can end it alone, so any one of them can hold it there by "
            "not acting. Fix: let one role end it alone (a refusal, or a timer that expires it), or accept "
            "that it may wait.")


def in_words(s: dict[str, Any]) -> str:
    how = f" (reached by {' → '.join(s['path'])})" if s["path"] else ""
    why = "; ".join(f"{n} is refused ({r.split(':')[0]})" for n, r in s["refused"].items())
    fix = ("decide " + ", ".join(s["undecided"]) + " in this stage, or " if s["undecided"] else "")
    return (f"A {s['object']} in {s['state']}, like {s['example']}{how}, cannot move: no role may act on it. "
            f"{why}. Fix: if it is meant to stay there, nothing needs to change; otherwise {fix}let some role act "
            "on it here, or refuse every action in this stage so it is final.")


__all__ = ["in_words", "stuck", "waits_in_words", "waits_on"]
