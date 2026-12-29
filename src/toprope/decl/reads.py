"""Which properties of which object types part of a check reads, through links and bound names."""
from __future__ import annotations

from .models import Domain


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
        return None if link is None else {(link.from_, None)}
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
