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

from ..decl.models import Deny, Domain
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


def in_words(s: dict[str, Any]) -> str:
    how = f" (reached by {' → '.join(s['path'])})" if s["path"] else ""
    why = "; ".join(f"{n} is refused ({r.split(':')[0]})" for n, r in s["refused"].items())
    fix = ("decide " + ", ".join(s["undecided"]) + " in this stage, or " if s["undecided"] else "")
    return (f"A {s['object']} in {s['state']}, like {s['example']}{how}, cannot move: no role may act on it. "
            f"{why}. Fix: if it is meant to stay there, nothing needs to change; otherwise {fix}let some role act "
            "on it here, or refuse every action in this stage so it is final.")


__all__ = ["in_words", "stuck"]
