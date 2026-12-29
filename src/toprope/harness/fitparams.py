"""Params read off the target (gaps 4 and 8 of the paid-media PoC).

A precondition that compares a param with what the target holds (`params.v == target.v`,
`params.amount <= target.limit * 2`) is met by no default param. For each such comparison, the
other side is evaluated on the target, and the param takes that value, and for a number the values
one step either side. Every equality is met at once (a read that must match two values), and each
other value is tried on top of them. The small world grows with these params as well as the
default ones, and a cell whose default params fail is tried with them.
"""
from __future__ import annotations

from typing import Any

from ..decl.models import Action
from ..expr import EvalError, evaluate, parse, paths_read
from ..expr.ast import Compare, Logical, Not, Path

MAX_VARIANTS = 12
HIGH = 2 ** 40           # as far as a limit is looked for


def _compares(node: Any):
    match node:
        case Compare():
            yield node
        case Logical(_, a, b):
            yield from _compares(a)
            yield from _compares(b)
        case Not(o):
            yield from _compares(o)


def _param(x: Any) -> str | None:
    return x.attrs[0] if isinstance(x, Path) and x.root == "params" and len(x.attrs) == 1 else None


def _reads_params(x: Any) -> bool:
    return any(p.root == "params" for p in paths_read(x))


def _typed(spec: Any, v: Any) -> Any:
    if spec.type == "integer" and isinstance(v, float) and v.is_integer():
        return int(v)
    if spec.type == "integer" and isinstance(v, float):
        return round(v)
    return v


def fitted_params(a: Action, env_for: Any, base: dict[str, Any]) -> list[dict[str, Any]]:
    """Params to try besides `base`, read off the target. `env_for(params)` gives the evaluation
    environment for the action on its target with those params."""
    eq: dict[str, Any] = {}
    other: list[tuple[str, Any]] = []
    env = env_for(base)
    for pre in a.preconditions:
        try:
            tree = parse(pre.check)
        except Exception:
            continue
        for c in _compares(tree):
            for mine, theirs, op in ((c.left, c.right, c.op), (c.right, c.left, c.op)):
                p = _param(mine)
                spec = a.params.get(p) if p else None
                if spec is None or spec.many or spec.ref or _reads_params(theirs):
                    continue
                try:
                    v = evaluate(theirs, env)
                except EvalError:
                    continue
                if v is None or isinstance(v, (list, dict)):
                    continue
                if spec.enum and v not in spec.enum:
                    continue
                v = _typed(spec, v)
                if op == "==":
                    eq.setdefault(p, v)
                elif isinstance(v, (int, float)) and not isinstance(v, bool):
                    step = 1 if spec.type == "integer" or isinstance(v, int) else 0.01
                    other += [(p, v), (p, _typed(spec, v + step)), (p, _typed(spec, v - step))]
                else:
                    other.append((p, v))
    out: list[dict[str, Any]] = []
    for cand in ([{**base, **eq}] if eq else []) + [{**base, **eq, p: v} for p, v in other]:
        if cand != base and cand not in out:
            out.append(cand)
    return out[:MAX_VARIANTS]


def _flip(f: Any, lo: int, hi: int) -> int | None:
    """The first integer in (lo, hi] where `f` differs from `f(lo)`, for a check that changes once."""
    try:
        a, b = f(lo), f(hi)
    except EvalError:
        return None
    if a == b or not isinstance(a, bool) or not isinstance(b, bool):
        return None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        try:
            if f(mid) == a:
                lo = mid
            else:
                hi = mid
        except EvalError:
            return None
    return hi


def carried_params(d: Any, a: Action, data: dict[str, Any], base: dict[str, Any],
                   env_at: Any) -> list[dict[str, Any]]:
    """Params that carry a limit from another action's check into this one (the PoC rerun's
    seeded flaw G5). When this action sets `target.p` from `params.q` and another action on the
    same object compares `target.p`, `q` takes the values either side of where that comparison
    changes on this target: a proposal just inside and just past the step another action approves
    by rule. `env_at(action, data)` gives the evaluation environment for that action on `data`."""
    out: list[dict[str, Any]] = []
    for eff in a.effects:
        for key, val in (eff.set or {}).items():
            if not (isinstance(key, str) and key.startswith("target.") and isinstance(val, str)
                    and val.startswith("params.")):
                continue
            prop, q = key.split(".", 1)[1], val.split(".", 1)[1]
            spec = a.params.get(q)
            if spec is None or spec.type not in ("integer", "number") or spec.many:
                continue
            nums = [abs(v) for v in data.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
            hi = max([1000, *nums]) * 100
            for name, x in d.actions.items():
                if x is a or x.target != a.target:
                    continue
                for pre in x.preconditions:
                    try:
                        tree = parse(pre.check)
                    except Exception:
                        continue
                    for c in _compares(tree):
                        if _reads_params(c) or not any(p.root == "target" and p.attrs[:1] == (prop,)
                                                       for p in paths_read(c)):
                            continue
                        t = _flip(lambda v, c=c, name=name: evaluate(c, env_at(name, {**data, prop: v})), 0, hi)
                        if t is None:
                            continue
                        for v in (t - 1, t):
                            cand = {**base, q: _typed(spec, v)}
                            if cand != base and cand not in out:
                                out.append(cand)
    return out[:MAX_VARIANTS]
