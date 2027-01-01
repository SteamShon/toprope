"""Operation steps, one or fanned out (ADR-0060 §2, ADR-0066 §3): what a step writes, read the same
way by the execution and by the joint explorer."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from ..decl.models import Domain, Operation, OperationStep
from ..expr import EvalError, Linked, NotRecorded, evaluate, parse
from .interpreter import Interpreter, ObjectView

Lookup = Callable[[str], tuple[str, dict[str, Any]] | None]


def listed_type(d: Domain, op: Operation, step: OperationStep) -> str | None:
    """The type of the objects that ids written out in a fan-out's list name (a param, a list in the
    expression). None when nothing says that they name objects: a tag given as a param."""
    a = d.actions.get(step.do)
    if step.target.strip() == "item" and a is not None:
        return a.object_type
    m = re.fullmatch(r"params\.([A-Za-z_][A-Za-z0-9_]*)", (step.for_each or "").strip())
    spec = op.params.get(m.group(1)) if m else None
    return spec.ref if spec is not None else None


def step_items(d: Domain, interp: Interpreter, op: Operation, step: OperationStep, params: dict[str, Any], actor: Any,
               lookup: Lookup, loads: bool = False) -> list[str] | None:
    """The ids a fan-out step is taken for, in the order the expression lists them; None for a
    step taken once. Read from the object `from` names, as it is now. Raises EvalError when `from`
    names no object, or `for_each` is not a list of objects or ids, and NotRecorded when it names an
    object that is not recorded: the step is taken for all of them or for none (ADR-0078). Its `listed`
    are the others. `loads`: the step's action reads its object from another system before it is decided,
    so an id written out that is not recorded yet is an item, as it is for the action alone."""
    if step.for_each is None:
        return None
    src = evaluate(parse(step.from_ or ""), interp._env(None, actor, params))
    found = lookup(str(src)) if isinstance(src, str) else None
    if found is None:
        raise EvalError(f"`from` gives {src!r}, which names no object")
    view = ObjectView(d, found[0], found[1], lookup)
    got = evaluate(parse(step.for_each), interp._env(view, actor, params))
    if not isinstance(got, list):
        raise EvalError(f"`for_each` gives {type(got).__name__}, not a list")
    if isinstance(got, Linked) and got.missing:
        raise _missing(got.obj, got.missing, got.owner, [str(x.get("id")) for x in got])
    out = []
    for x in got:
        oid = x.get("id") if isinstance(x, Mapping) else x
        if not isinstance(oid, str):
            raise EvalError(f"`for_each` gives {x!r}, which is not an object or an id")
        out.append(oid)
    of = None if isinstance(got, Linked) else listed_type(d, op, step)
    if of is not None:
        kinds = {i: (lookup(i) or (None,))[0] for i in out}
        missing = tuple(i for i, t in kinds.items() if t != of and not (loads and t is None))
        if missing:
            given = re.match(r"params\b", (step.for_each or "").strip())      # the caller's own ids, or read from `from`
            raise _missing(of, missing, of if given else found[0], [i for i in out if i not in missing])
    return out


def _missing(obj: str, ids: tuple[str, ...], owner: str, listed: list[str]) -> NotRecorded:
    e = NotRecorded("for_each", obj, ids, owner)
    e.listed = listed
    return e


def stopped_in_world(d: Domain) -> dict[str, str]:
    """The operations with a fan-out whose list names an object the examples do not have, and why: the step
    is refused there, so nothing after it was tried on that example (ADR-0078)."""
    objects = {data["id"]: (t, data) for fx in d.world.fixtures for t, data in fx.items() if "id" in data}
    from .model import SYSTEM
    interp, out = Interpreter(d), {}
    interp.scan = lambda t: [(i, s) for i, (o, s) in objects.items() if o == t]
    for name, op in d.operations.items():
        for k, step in enumerate(op.steps):
            m = re.fullmatch(r"params\.([A-Za-z_][A-Za-z0-9_]*)", (step.from_ or "").strip())
            spec = op.params.get(m.group(1)) if m else None
            for oid in [i for i, (t, _) in objects.items() if spec is not None and t == spec.ref]:
                try:
                    step_items(d, interp, op, step, {m.group(1): oid}, SYSTEM, objects.get)      # type: ignore[union-attr]
                except NotRecorded as e:
                    out.setdefault(name, f"step {k + 1} stops for the example {oid}: its list names "
                                   f"{', '.join(map(str, e.ids))}, which the examples do not have as a {e.obj}")
                except EvalError:
                    pass
    return out


def step_command(interp: Interpreter, step: OperationStep, params: dict[str, Any], actor: Any,
                 item: str | None = None) -> tuple[Any, dict[str, Any]]:
    """The target and params of one step, for one item of a fan-out step."""
    env = interp._env(None, actor, params)
    if item is not None:
        env = replace(env, roots={**env.roots, "item": item})
    return evaluate(parse(step.target), env), {p: evaluate(parse(src), env) for p, src in step.params.items()}


def step_key(run_id: str, k: int, item: str | None) -> str:
    """`op:<run>:<k>`, or `op:<run>:<k>:<item>` for an item of a fan-out step."""
    return f"op:{run_id}:{k}" if item is None else f"op:{run_id}:{k}:{item}"
