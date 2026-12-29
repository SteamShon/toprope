"""Harness mutants: a check never seen failing proves nothing.

Each mutant is the declaration with one seeded break, given to the execution level only. The
model level and every expectation still read the real declaration, so the mutant stands for an
implementation that drifted from it: a skipped precondition, a wrong transition, a missing role
check, a dropped effect. The harness must report a finding for each one ("killed"). A mutant
that survives is a break the harness cannot see: a precondition no case makes false, a cell no
case reaches, an effect no check reads. `run_mutants` reports survivors; `toprope-harness
--mutants` exits 1 on one. A survivor can be equivalent to the declaration in every state the
harness can build; then say so where the domain's harness results are reviewed.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from ..decl.models import ActorRule, Deny, Domain, Target
from ..errors import fixed


@dataclass(frozen=True)
class Mutant:
    id: str                 # <operator>:<where>
    description: str        # the seeded break, in domain words
    implementation: Domain
    others: tuple[Domain, ...] = ()     # the same break elsewhere: one of them noticed is enough


def _raw(d: Domain) -> dict[str, Any]:
    return d.model_dump(by_alias=True, exclude_none=True)


def _to(c: Any) -> str | None:
    if isinstance(c, Target):
        return c.to
    return c if isinstance(c, str) and c not in ("n/a", "undecided") else None


def mutants(d: Domain) -> Iterator[Mutant]:
    """Every single-break mutant of the declaration, in a fixed order."""
    base = _raw(d)

    def make(mid: str, text: str, change) -> Mutant | None:
        raw = copy.deepcopy(base)
        change(raw)
        try:
            return Mutant(mid, text, Domain.model_validate(raw))
        except ValueError:            # the break is not expressible as a declaration
            return None

    out: list[Mutant | None] = []
    for name, a in d.actions.items():
        for k, p in enumerate(a.preconditions):
            out.append(make(f"skip-precondition:{name}.{p.id}", f"{name} does not check {p.id}",
                            lambda r, n=name, k=k: r["actions"][n]["preconditions"].pop(k)))
            shorts = [make(f"short-sum:{name}.{p.id}", f"{name}: the sum of {p.id} leaves out {of}, or another example",
                           lambda r, n=name, k=k, text=text: r["actions"][n]["preconditions"][k].update(check=text))
                      for of, text in _short_sums(d, a.object_type, p.check)]
            if shorts and shorts[0] is not None:
                out.append(replace(shorts[0], others=tuple(m.implementation for m in shorts[1:] if m is not None)))
        roles = [r.role if isinstance(r, ActorRule) else r for r in a.actor]
        if len(roles) > 1:
            for k, role in enumerate(roles):
                out.append(make(f"drop-role:{name}.{role}", f"{role} may no longer {name}",
                                lambda r, n=name, k=k: r["actions"][n]["actor"].pop(k)))
        for k, e in enumerate(a.effects):
            for key in e.set or {}:
                out.append(make(f"skip-effect:{name}.{key}", f"{name} does not set {key}",
                                lambda r, n=name, k=k, key=key: r["actions"][n]["effects"][k]["set"].pop(key)))
        if a.approvals is not None:                                     # ADR-0066 §2
            spec = a.approvals
            out.append(make(f"skip-approvals:{name}", f"{name} applies without waiting for approvals",
                            lambda r, n=name: r["actions"][n].pop("approvals")))
            if spec.count is not None and spec.count > 1:
                out.append(make(f"lower-count:{name}", f"{name} applies after {spec.count - 1} approval(s)",
                                lambda r, n=name: r["actions"][n]["approvals"].update(count=spec.count - 1)))
            for k, role in enumerate(spec.from_each or []):
                if len(spec.from_each) > 1:
                    out.append(make(f"drop-approver:{name}.{role}", f"{name} no longer waits for {role}",
                                    lambda r, n=name, k=k: r["actions"][n]["approvals"]["from_each"].pop(k)))
    for obj, tr in d.transitions.items():
        states = list(tr.matrix)
        for state, cells in tr.matrix.items():
            for action, c in cells.items():
                cell = ["transitions", obj, "matrix", state, action]
                to = _to(c)
                if to is not None:
                    out.append(make(f"deny-cell:{obj}.{state}.{action}", f"{action} is refused in {state}",
                                    lambda r, cell=cell: _set(r, cell, {"deny": "Refused by a mutant."})))
                    other = next((s for s in states if s != to), None)
                    if other is not None:
                        out.append(make(f"retarget-cell:{obj}.{state}.{action}",
                                        f"{action} in {state} leads to {other}, not {to}",
                                        lambda r, cell=cell, other=other: _set(r, cell, other)))
                elif isinstance(c, Deny):
                    out.append(make(f"allow-cell:{obj}.{state}.{action}", f"{action} is allowed in {state}",
                                    lambda r, cell=cell, state=state: _set(r, cell, state)))
    yield from (m for m in out if m is not None)


MOST_EXAMPLES = 8        # examples left out of a sum, one at a time


def _short_sums(d: Domain, obj: str | None, check: str) -> list[tuple[str, str]]:
    """The check with one example left out of its sums (ADR-0077 §4), for each example of a type they add.
    It is left out by what it holds, since the harness runs a case on copies with ids of their own."""
    from ..decl.validate import _item_type
    from ..expr import parse
    from ..expr.ast import Call, Compare, Literal, Logical, Not, Path
    from ..expr.eval import bound_name
    from ..expr.text import nodes, rewrite, unparse

    def summed(n: Any) -> str | None:
        return _item_type(d, n.args[0], obj, {}) if isinstance(n, Call) and n.name == "sum" and bound_name(n) else None
    tree, out = parse(check), []
    kinds = {summed(n) for n in nodes(tree)} - {None}
    for kind, data in [next(iter(fx.items())) for fx in d.world.fixtures]:
        held = [(k, v) for k, v in data.items() if kind in d.objects and k in d.objects[kind].properties
                and isinstance(v, (str, int, float))]
        if kind not in kinds or not held or len(out) == MOST_EXAMPLES:
            continue

        def short(n: Any, kind: str = kind, held: Any = held) -> Any:
            if summed(n) != kind:
                return n
            same = None
            for k, v in held:
                one = Compare("==", Path(bound_name(n), (k,)), Literal(v))
                same = one if same is None else Logical("and", same, one)
            other = Not(same)
            return Call("sum", (*n.args[:3], other if len(n.args) == 3 else Logical("and", n.args[3], other)))
        out.append((data["id"], unparse(rewrite(tree, short))))
    return out


def _set(raw: dict[str, Any], path: list[str], value: Any) -> None:
    node = raw
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def _words_only(f: Any) -> bool:
    """A parity finding whose levels decided the same and say it in other words: a refusal quotes its
    check, so a changed check always shows there, whether or not a case tells the two apart."""
    said = [x for x in (f.detail or {}).values() if isinstance(x, dict) and "status" in x] if f.kind == "parity" else []
    return len(said) > 1 and all({**x, "reason": None} == {**said[0], "reason": None} for x in said)


def run_mutants(d: Domain, *, limit: int | None = None, **harness_kw: Any) -> dict[str, Any]:
    """Run the harness once per mutant (model and execution levels, no exploration or races, so
    each run is fast and reproducible) and report which mutants it killed."""
    from .run import Harness
    killed, survived = [], []
    for k, m in enumerate(mutants(d)):
        if limit is not None and k >= limit:
            break
        row, found = {"mutant": m.id, "break": m.description}, []
        for broken in (m.implementation, *m.others):
            r = Harness(d, levels=("model", "execution"), implementation=broken, **harness_kw).run(
                explore_examples=0, races=False)
            found = [f for f in r.findings if not (m.id.startswith("short-sum:") and _words_only(f))]
            if found:
                break
        if not found:
            survived.append(row)
        else:
            row["caught_by"] = sorted({f.kind for f in found})
            killed.append(row)
    total = len(killed) + len(survived)
    return {"total": total, "killed": killed, "survived": survived,
            "score": round(len(killed) / total, 3) if total else None}


# -- an attached implementation (ADR-0060 §5) ------------------------------------------------------
REFUSED = {"status": "denied", "code": "matrix",
           "reason": fixed("Refused by a mutant.", "nothing to fix here: the harness must report this seeded break")}


class _Mutated:
    """An attached level with one seeded break in what it answers. Its code cannot be edited, so
    the break wraps its surface: an admitted command refused, a refused one reported admitted, or
    the state after a write changed."""

    def __init__(self, inner: Any, op: str, action: str, field: str | None = None, other: Any = None):
        self.inner, self.op, self.action, self.field, self.other = inner, op, action, field, other
        self.name, self.compares = inner.name, inner.compares
        self._over: dict[str, dict[str, Any]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _bend(self, st: dict[str, Any]) -> dict[str, Any]:
        st = dict(st)
        if self.op == "drop-effect":
            st.pop(self.field, None)
        else:
            st[self.field] = self.other
        return st

    def do(self, actor: Any, action: str, target: str, params: dict[str, Any], key: str) -> dict[str, Any]:
        if action != self.action:
            return self.inner.do(actor, action, target, params, key)
        if self.op == "refuse":
            return dict(REFUSED)
        o = self.inner.do(actor, action, target, params, key)
        if self.op == "admit":
            return o if o.get("status") == "ok" else {"status": "ok", "state": self.inner.state(target)}
        if o.get("status") == "ok" and isinstance(o.get("state"), dict):
            self._over[target] = self._bend(o["state"])
            return {**o, "state": self._over[target]}
        return o

    def state(self, oid: str) -> Any:
        return self._over.get(oid) or self.inner.state(oid)

    def lookup(self, oid: str) -> Any:
        found = self.inner.lookup(oid)
        return (found[0], self._over[oid]) if found and oid in self._over else found


def surface_mutants(d: Domain) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(id, the break in domain words, the wrapper's arguments), in a fixed order."""
    for name, a in d.actions.items():
        if a.target is None:
            continue
        yield f"refuse:{name}", f"{name} is always refused", {"op": "refuse", "action": name}
        yield f"admit:{name}", f"{name} is reported done when it was refused", {"op": "admit", "action": name}
        tr = d.transitions.get(a.target)
        if tr is not None:
            targets = {_to(c) for cells in tr.matrix.values() for an, c in cells.items() if an == name} - {None}
            for to in sorted(targets):
                other = next((st for st in tr.matrix if st != to), None)
                if other is not None:
                    yield (f"wrong-state:{name}.{to}", f"{name} leaves the {a.target} {other}, not {to}",
                           {"op": "wrong-state", "action": name, "field": tr.field, "other": other})
                    break
        for e in a.effects:
            for key in e.set or {}:
                f = key.split(".", 1)[1] if key.startswith("target.") else key
                yield (f"drop-effect:{name}.{f}", f"{name} does not set {f}",
                       {"op": "drop-effect", "action": name, "field": f})


def run_surface_mutants(d: Domain, level: str, factory: Any, *, limit: int | None = None,
                        **harness_kw: Any) -> dict[str, Any]:
    """Run the harness on the model and the attached level once per seeded break of that level,
    and report which it killed, with the kinds of finding that killed each."""
    from .run import Harness
    killed, survived = [], []
    for k, (mid, text, kw) in enumerate(surface_mutants(d)):
        if limit is not None and k >= limit:
            break
        def make(dd: Domain, clock: Any, kw: dict[str, Any] = kw) -> Any:
            return _Mutated(factory(dd, clock), **kw)
        r = Harness(d, levels=("model", level), attached={level: make}, **harness_kw).run(
            explore_examples=0, races=False)
        row = {"mutant": mid, "break": text}
        if r.ok:
            survived.append(row)
        else:
            row["caught_by"] = sorted({f.kind for f in r.findings})
            killed.append(row)
    total = len(killed) + len(survived)
    return {"total": total, "killed": killed, "survived": survived,
            "score": round(len(killed) / total, 3) if total else None}


__all__ = ["Mutant", "mutants", "run_mutants", "run_surface_mutants", "surface_mutants"]
