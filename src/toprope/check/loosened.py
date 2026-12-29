"""A precondition whose check now lets through what it refused (gap 5 of umbrella
`rerun-findings`, the seeded flaw G4).

A number mistyped in a check (`* 150` written `* 1500`) is self-consistent: every level reads the
same declaration, so no case the harness makes can tell. The change check can: for each
precondition kept under the same id with a new check, both checks are evaluated on every world
example of the action's target, with the default params, the params read off the target
(`fitparams.py`), and for each number param the values where either check changes its answer and
one below (a binary search, since the param may sit inside arithmetic: `params.x * 100 <= …`). A point the new check allows and the old one refused is a widening, given with
its values; the reverse is a narrowing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..decl.models import Domain
from ..expr import EvalError, evaluate, parse

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _holds(check: str, env: Any) -> bool | None:
    try:
        return evaluate(parse(check), env) is True
    except EvalError:
        return None


HI = 2 ** 40


def _flips(f: Any) -> list[int]:
    """Where a check over one integer changes its answer, between 0 and HI (and -HI and 0), and one below."""
    out = []
    for lo, hi in ((0, HI), (-HI, 0)):
        a, b = f(lo), f(hi)
        if a is None or b is None or a == b:
            continue
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if f(mid) == a:
                lo = mid
            else:
                hi = mid
        out += [lo, hi]
    return out


def loosened(new: Domain, old: Domain) -> list[tuple[str, str, str]]:
    from ..harness.fitparams import fitted_params
    from ..harness.world import default_params, world_actors
    from ..semantics.interpreter import ObjectView
    from ..semantics.model import ReferenceModel
    out: list[tuple[str, str, str]] = []
    m = None
    for name, a in new.actions.items():
        b = old.actions.get(name)
        if b is None or a.target is None:
            continue
        was = {p.id: p.check for p in b.preconditions}
        changed = [(p.id, p.check, was[p.id]) for p in a.preconditions if p.id in was and p.check != was[p.id]]
        if not changed:
            continue
        if m is None:
            m = ReferenceModel(new, clock=lambda: NOW)
            actor = next(iter(world_actors(new).values()), None)
            fixtures = [next(iter(fx.items())) for fx in new.world.fixtures]
        base = default_params(new, a, fixtures, lambda: NOW)
        wider, narrower = None, None
        for obj, data in fixtures:
            if obj != a.object_type:
                continue

            def env(prm: dict[str, Any], data: dict[str, Any] = data) -> Any:
                return m.interp._env(ObjectView(new, obj, data, m.lookup, partial=True), actor, prm)
            tries = [base, *fitted_params(a, env, base), *fitted_params(b, env, base)]
            for p, spec in a.params.items():
                if spec.type not in ("integer", "number") or spec.many or p not in base:
                    continue
                for _, now_check, old_check in changed:
                    for check in (old_check, now_check):   # just past the old limit first: the clearest example
                        tries += [{**base, p: v} for v in _flips(lambda v, c=check: _holds(c, env({**base, p: v})))]
            for params in tries:
                for pid, now_check, old_check in changed:
                    n, o = _holds(now_check, env(params)), _holds(old_check, env(params))
                    if n is True and o is False and wider is None:
                        wider = (pid, data["id"], params, now_check, old_check)
                    if n is False and o is True and narrower is None:
                        narrower = (pid, data["id"], params)
        if wider:
            pid, at, params, now_check, old_check = wider
            shown = ", ".join(f"{k}={v}" for k, v in params.items())
            out.append(("warning", f"actions.{name}.preconditions.{pid}",
                        f"{name}: precondition {pid} now lets through what it refused, e.g. on {at} with {shown}: "
                        f"`{now_check}` holds, `{old_check}` did not"))
        elif narrower:
            out.append(("info", f"actions.{name}.preconditions.{narrower[0]}",
                        f"{name}: precondition {narrower[0]} is narrower"))
    return out


__all__ = ["loosened"]
