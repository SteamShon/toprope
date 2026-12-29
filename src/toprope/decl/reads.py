"""Which properties of which object types part of a check reads, through links and bound names."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import Domain


@dataclass(frozen=True)
class Sum:
    """A sum() that decides an action: the type it adds, the list it adds over, and the link that puts an object
    in that list when it is `referrers()` (None for a list some object keeps)."""
    where: str
    item: str
    over: Any
    link: str | None
    reads: frozenset[tuple[str, str | None]] | None        # None when it cannot be told

    @property
    def types(self) -> list[str]:
        """Every type whose facts are in the total."""
        return sorted({self.item} | {t for t, p in self.reads or () if p is not None})


def sums_deciding(d: Domain, action: str) -> list[Sum]:
    """Every sum over objects in what decides `action`: its preconditions, the `check` rules on what it touches
    in any stage, its actors' `where`, its type's invariants, and what it sets
    and sends (ADR-0077 §3)."""
    from ..expr import parse
    from .rules import covering
    a = d.actions[action]
    obj, tr = a.object_type, d.transitions.get(a.object_type or "")
    checks = {f"actions.{action}.{p.id}": p.check for p in a.preconditions}
    for state in [None, *(tr.matrix if tr else ())]:
        for rid, r in covering(d, action, state):
            if (src := getattr(r.requires, "check", None)) is not None:
                checks[f"rules.{rid}"] = src
    for k, r in enumerate(a.actor):
        if (src := getattr(r, "where", None)) is not None:
            checks[f"actions.{action}.actor[{k}]"] = src
    checks |= {f"invariants.{i.id}": i.check for i in d.invariants if i.on == obj and i.scope == "aggregate"}
    for k, e in enumerate(a.effects):
        checks |= {f"actions.{action}.effects[{k}].{f}": v for f, v in {**(e.set or {}), **(e.with_ or {})}.items()
                   if isinstance(v, str) and "sum" in v}
    return [s for where, src in checks.items() for s in _sums(d, parse(src), where, {"target": obj, "new": obj})]


def _sums(d: Domain, node: Any, where: str, scope: dict[str, str | None]) -> list[Sum]:
    from ..expr.ast import Call
    from ..expr.eval import bound_name
    from ..expr.text import parts
    from .validate import _item_type
    if not (isinstance(node, Call) and (b := bound_name(node)) is not None):
        return [s for k in parts(node) for s in _sums(d, k, where, scope)]
    over = node.args[0]
    item = _item_type(d, over, scope.get("target"), {k: v for k, v in scope.items() if k != "target"})
    out = []
    if node.name == "sum" and item in d.objects:
        link = over.args[0].value if isinstance(over, Call) else None
        out = [Sum(where, item, over, link, None if (got := fields_read(d, node, scope)) is None else frozenset(got))]
    return out + [s for k in (over, *node.args[2:]) for s in _sums(d, k, where, {**scope, b: item})]


def fields_read(d: Domain, node, scope: dict[str, str | None]) -> set[tuple[str, str | None]] | None:
    """`(object type, property)` for every value the expression reads, and `(object type, None)` for every
    object it passes through. `scope` gives the type of each name that is an object (`target`, a bound
    item). None when a type cannot be told, so a caller cannot take what is missing for nothing."""
    from ..expr.ast import Call, Literal, Path
    from ..expr.eval import bound_name
    from ..expr.text import parts
    from .validate import _item_type
    if isinstance(node, Path):
        if node.root in ("params", "actor"):
            return set()
        cur, out = scope.get("target" if node.root == "new" else node.root), set()
        if cur is None:
            return None
        out.add((cur, None))
        for a in node.attrs:
            link = d.links.get(a)
            if link is not None and link.from_ == cur:
                cur = link.to
                out.add((cur, None))
                continue
            if a != "id":
                out.add((cur, a))
            break
        return out
    out = set()
    inner = dict(scope)
    if isinstance(node, Call) and node.name == "referrers":
        link = d.links.get(node.args[0].value) if node.args and isinstance(node.args[0], Literal) else None
        of = fields_read(d, node.args[1], scope) if len(node.args) == 2 else set()
        return None if link is None or of is None else {(link.from_, None)} | of
    if isinstance(node, Call) and (b := bound_name(node)) is not None:
        got = fields_read(d, node.args[0], scope)
        inner[b] = _item_type(d, node.args[0], scope.get("target"), {k: v for k, v in scope.items() if k != "target"})
        if got is None or inner[b] is None:
            return None
        out |= got
        kids = node.args[2:]
    else:
        kids = parts(node)
    for k in kids:
        got = fields_read(d, k, inner)
        if got is None:
            return None
        out |= got
    return out
