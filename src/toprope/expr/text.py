"""An expression as text again: parsed, it gives the same expression."""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from .ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Node, Not, Path

_BINDS = {"or": 1, "and": 2, "not": 3, "compare": 4, "sum": 5, "times": 6, "neg": 7, "atom": 8}


def _literal(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return format(Decimal(repr(v)), "f") if isinstance(v, float) else str(v)       # the language has no exponent


def unparse(node: Node) -> str:
    def at(n: Node, least: int) -> str:
        text, binds = write(n)
        return text if binds >= least else f"({text})"

    def write(n: Node) -> tuple[str, int]:
        match n:
            case Literal(v):
                return _literal(v), _BINDS["atom"]
            case Path():
                return n.dotted(), _BINDS["atom"]
            case ListLit(items):
                return "[" + ", ".join(at(i, 0) for i in items) + "]", _BINDS["atom"]
            case Call(name, args):
                return f"{name}({', '.join(at(a, 0) for a in args)})", _BINDS["atom"]
            case Not(x):
                return f"not {at(x, _BINDS['not'])}", _BINDS["not"]
            case Neg(x):
                return f"-{at(x, _BINDS['neg'])}", _BINDS["neg"]
            case Logical(op, a, b) | Arith(op, a, b):
                k = _BINDS[op] if op in _BINDS else _BINDS["times" if op == "*" else "sum"]
                return f"{at(a, k)} {op} {at(b, k + 1)}", k
            case Compare(op, a, b):
                k = _BINDS["compare"]
                return f"{at(a, k + 1)} {op.replace('_', ' ')} {at(b, k + 1)}", k
        raise TypeError(f"not an expression: {n!r}")
    return at(node, 0)


def rewrite(node: Node, f: Callable[[Node], Node]) -> Node:
    """The expression with `f` applied to every node, the inner ones first."""
    match node:
        case ListLit(items):
            node = ListLit(tuple(rewrite(i, f) for i in items))
        case Call(name, args):
            node = Call(name, tuple(rewrite(a, f) for a in args))
        case Not(x):
            node = Not(rewrite(x, f))
        case Neg(x):
            node = Neg(rewrite(x, f))
        case Logical(op, a, b):
            node = Logical(op, rewrite(a, f), rewrite(b, f))
        case Compare(op, a, b):
            node = Compare(op, rewrite(a, f), rewrite(b, f))
        case Arith(op, a, b):
            node = Arith(op, rewrite(a, f), rewrite(b, f))
    return f(node)


def parts(node: Node) -> tuple[Node, ...]:
    """The expressions a node is made of."""
    match node:
        case ListLit(items):
            return items
        case Call(_, args):
            return args
        case Not(x) | Neg(x):
            return (x,)
        case Logical(_, a, b) | Compare(_, a, b) | Arith(_, a, b):
            return a, b
    return ()


def nodes(node: Node) -> list[Node]:
    """Every node of the expression, the inner ones first."""
    out: list[Node] = []
    rewrite(node, lambda n: out.append(n) or n)
    return out
