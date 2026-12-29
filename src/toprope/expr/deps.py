"""Dependency extraction: which paths does an expression read? (ADR-0013)"""

from __future__ import annotations

from .ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Node, Not, Path
from .eval import bound_name


def paths_read(node: Node) -> set[Path]:
    """Every path the expression reads, as written. Linked objects are resolved by the caller
    against the declaration (a path through a link depends on the link and its target type)."""
    out: set[Path] = set()

    def walk(n: Node, bound: frozenset[str] = frozenset()) -> None:
        match n:
            case Path() if n.root in bound:          # a quantifier's item, not a root (ADR-0059)
                pass
            case Path():
                out.add(n)
            case Literal():
                pass
            case ListLit(items):
                for i in items:
                    walk(i, bound)
            case Call(_, args) if (b := bound_name(n)) is not None:
                walk(args[0], bound)
                for a in args[2:]:
                    walk(a, bound | {b})
            case Call(_, args):
                for a in args:
                    walk(a, bound)
            case Not(o) | Neg(o):
                walk(o, bound)
            case Logical(_, a, b) | Compare(_, a, b) | Arith(_, a, b):
                walk(a, bound)
                walk(b, bound)

    walk(node)
    return out
