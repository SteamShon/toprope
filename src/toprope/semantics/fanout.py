"""Operation steps, one or fanned out (ADR-0060 §2, ADR-0066 §3): what a step writes, read the same
way by the execution and by the joint explorer."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from ..decl.models import Domain, OperationStep
from ..expr import EvalError, evaluate, parse
from .interpreter import Interpreter, ObjectView

Lookup = Callable[[str], tuple[str, dict[str, Any]] | None]


def step_items(d: Domain, interp: Interpreter, step: OperationStep, params: dict[str, Any], actor: Any,
               lookup: Lookup) -> list[str] | None:
    """The ids a fan-out step is taken for, in the order the expression lists them; None for a
    step taken once. Read from the object `from` names, as it is now. Raises EvalError when `from`
    names no object, or `for_each` is not a list of objects or ids."""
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
    out = []
    for x in got:
        oid = x.get("id") if isinstance(x, Mapping) else x
        if not isinstance(oid, str):
            raise EvalError(f"`for_each` gives {x!r}, which is not an object or an id")
        out.append(oid)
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
