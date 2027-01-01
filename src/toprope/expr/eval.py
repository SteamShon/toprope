"""Pure evaluator for the check language."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from fractions import Fraction
from math import isfinite
from typing import Any

from .ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Node, Not, Path


class EvalError(ValueError):
    """A check could not be evaluated (type error, unknown root or function)."""


class NotRecorded(EvalError):
    """A quantifier ranges over linked objects of which some are not recorded here, so what it says
    of all of them cannot be told (ADR-0077). `ids` are those objects', of the type `obj`,
    named by a list of an `owner`."""

    def __init__(self, name: str, obj: str, ids: tuple[str, ...], owner: str):
        super().__init__(f"{name}() ranges over {obj} objects that are not recorded here")
        self.obj, self.ids, self.owner = obj, ids, owner
        self.listed: list[str] = []            # in a fan-out, the ids of the ones that are recorded


class Linked(list):
    """The objects a many-link names, without those that are not recorded (`missing`, by id)."""

    def __init__(self, items: Any, obj: str, missing: tuple[str, ...], owner: str):
        super().__init__(items)
        self.obj, self.missing, self.owner = obj, missing, owner


@dataclass
class Env:
    """Evaluation environment.

    `roots` maps root names (`target`, `actor`, `params`, ...) to values. Mappings and objects
    are both accepted: attribute access looks up a key first, then an attribute. `clock`
    supplies `now()`, so tests and the harness can use a virtual clock (docs/semantics.md §4).
    """

    roots: Mapping[str, Any]
    clock: Callable[[], datetime] | None = None
    functions: Mapping[str, Callable[..., Any]] = field(default_factory=dict)


def _get(value: Any, name: str) -> Any:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _as_utc(t: datetime) -> datetime:
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _days_since(env: Env, t: Any, unit: float = 86400, name: str = "days_since") -> Any:
    if t is None:
        return None
    if env.clock is None:
        raise EvalError(f"{name}() needs a clock")
    if isinstance(t, str):
        try:
            t = datetime.fromisoformat(t)
        except ValueError as e:
            raise EvalError(f"{name}(): not an ISO datetime: {t!r}") from e
    elif isinstance(t, date) and not isinstance(t, datetime):
        t = datetime(t.year, t.month, t.day)
    if not isinstance(t, datetime):
        raise EvalError(f"{name}() expects a datetime, got {type(t).__name__}")
    # Naive times are UTC, so aware and naive values compare consistently.
    return (_as_utc(env.clock()) - _as_utc(t)).total_seconds() / unit


# all(XS, x, P), any(XS, x, P), count(XS, x, P) (ADR-0059); sum(XS, x, E) and sum(XS, x, E, P) (ADR-0077)
QUANTIFIERS = ("all", "any", "count", "sum")
ROOT_NAMES = ("target", "actor", "params", "new", "old")


def bound_name(node: Call) -> str | None:
    """The name a quantifier binds: its second argument, a bare name (ADR-0059). None when the
    call is not a quantifier."""
    if node.name not in QUANTIFIERS or len(node.args) not in ((3, 4) if node.name == "sum" else (3,)):
        return None
    b = node.args[1]
    return b.root if isinstance(b, Path) and not b.attrs else None


def _quantify(node: Call, env: Env) -> Any:
    name = bound_name(node)
    if name is None:
        raise EvalError(f"{node.name}(XS, x, {'E' if node.name == 'sum' else 'P'}) binds a bare name as its second argument")
    if name in env.roots or name in ROOT_NAMES:
        raise EvalError(f"{node.name}(): {name!r} is already a name here; bind another")
    items = evaluate(node.args[0], env)
    if not isinstance(items, (list, tuple)):
        raise EvalError(f"{node.name}() expects a list, got {type(items).__name__}")
    if isinstance(items, Linked) and items.missing:      # whatever the others say: a part is not the whole
        raise NotRecorded(node.name, items.obj, items.missing, items.owner)
    if node.name == "sum":
        return _sum(node, name, items, env)
    hits = 0
    for item in items:
        v = evaluate(node.args[2], Env({**env.roots, name: item}, env.clock, env.functions))
        if not isinstance(v, bool):
            raise EvalError(f"{node.name}(): the predicate gave {type(v).__name__}, not a boolean")
        if node.name == "any" and v:
            return True
        if node.name == "all" and not v:
            return False
        hits += v
    return {"all": True, "any": False}.get(node.name, hits)


def _exact(v: int | float) -> Fraction:
    """A number as it is written: `0.1` is a tenth, not the nearest binary fraction."""
    return Fraction(repr(v)) if isinstance(v, float) else Fraction(v)


def _float(v: Fraction) -> float:
    try:
        return float(v)
    except OverflowError:
        raise EvalError("the number is too large") from None


def _sum(node: Call, name: str, items: Any, env: Env) -> Any:
    """`sum(XS, x, E)`, or of the items where P holds: `sum(XS, x, E, P)`. An object the list names twice is
    added once. Decimals are added as they are written (ADR-0077 §1)."""
    total, seen = Fraction(0), set()
    for item in items:
        if isinstance(items, Linked):
            if item["id"] in seen:
                continue
            seen.add(item["id"])
        inner = Env({**env.roots, name: item}, env.clock, env.functions)
        if len(node.args) == 4:
            p = evaluate(node.args[3], inner)
            if not isinstance(p, bool):
                raise EvalError(f"sum(): the predicate gave {type(p).__name__}, not a boolean")
            if not p:
                continue
        v = evaluate(node.args[2], inner)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or (isinstance(v, float) and not isfinite(v)):
            raise EvalError(f"sum(): an item gave {v if isinstance(v, float) else type(v).__name__}, not a number")
        total += _exact(v)
    return int(total) if total.denominator == 1 else _float(total)


def _scalars(name: str, v: Any) -> list[Any]:
    if not isinstance(v, (list, tuple)) or any(isinstance(x, (list, tuple, dict, bool)) or x is None for x in v):
        raise EvalError(f"{name}() expects lists of strings or numbers, got {v!r}")
    return list(v)


def _call(node: Call, env: Env) -> Any:
    if bound_name(node) is not None or (node.name in ("all", "any", "sum") and len(node.args) == 3):
        return _quantify(node, env)
    args = [evaluate(a, env) for a in node.args]
    match node.name, len(args):
        case "count", 1:
            v = args[0]
            if v is None:
                return 0
            if isinstance(v, (list, tuple, set, frozenset, Mapping, str)):
                return len(v)
            raise EvalError(f"count() expects a collection, got {type(v).__name__}")
        case "exists", 1:
            return args[0] is not None
        case "now", 0:
            if env.clock is None:
                raise EvalError("now() needs a clock")
            return env.clock()
        case "days_since", 1:
            return _days_since(env, args[0])
        case "hours_since", 1:
            return _days_since(env, args[0], 3600, "hours_since")
        case "minutes_since", 1:
            return _days_since(env, args[0], 60, "minutes_since")
        case "subset", 2:
            a, b = _scalars("subset", args[0]), _scalars("subset", args[1])
            return all(x in b for x in a)
        case "same", 2:
            a, b = _scalars("same", args[0]), _scalars("same", args[1])
            return set(a) == set(b)
    if node.name in env.functions:
        return env.functions[node.name](*args)
    raise EvalError(f"unknown function {node.name}/{len(args)}")


_ORDER = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}


def evaluate(node: Node, env: Env) -> Any:
    match node:
        case Literal(value):
            return value
        case ListLit(items):
            return [evaluate(i, env) for i in items]
        case Path(root, attrs):
            if root not in env.roots:
                raise EvalError(f"unknown root {root!r}")
            v = env.roots[root]
            for a in attrs:
                v = _get(v, a)
            return v
        case Call():
            return _call(node, env)
        case Not(operand):
            return not _truth(evaluate(operand, env))
        case Neg(operand):
            v = evaluate(operand, env)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise EvalError(f"cannot negate {type(v).__name__}")
            return -v
        case Logical("and", left, right):
            return _truth(evaluate(left, env)) and _truth(evaluate(right, env))
        case Logical("or", left, right):
            return _truth(evaluate(left, env)) or _truth(evaluate(right, env))
        case Arith(op, left, right):
            a, b = evaluate(left, env), evaluate(right, env)
            if op == "+" and (isinstance(a, str) or isinstance(b, str)):
                # String joining (ADR-0024): a string with a string or an integer. Floats,
                # booleans, null and lists fail closed, so no value is rendered ambiguously.
                if all(isinstance(x, str) or (isinstance(x, int) and not isinstance(x, bool)) for x in (a, b)):
                    return f"{a}{b}"
                raise EvalError(f"cannot join {type(a).__name__} and {type(b).__name__}")
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (a, b)):
                raise EvalError(f"cannot apply {op} to {type(a).__name__} and {type(b).__name__}")
            if isinstance(a, float) or isinstance(b, float):        # decimals as they are written (ADR-0077 §1)
                if not all(isfinite(x) for x in (a, b) if isinstance(x, float)):
                    raise EvalError(f"cannot apply {op} to a number that is not finite")
                a, b = _exact(a), _exact(b)
            v = a + b if op == "+" else a - b if op == "-" else a * b
            return _float(v) if isinstance(v, Fraction) else v
        case Compare(op, left, right):
            a, b = _times(evaluate(left, env), evaluate(right, env))
            if op == "==":
                return a == b
            if op == "!=":
                return a != b
            if op in ("in", "not_in"):
                # The right side must be a list. A null list is an error, not "empty", so a
                # missing list never silently allows (fail closed). Use count()/exists() to be explicit.
                if not isinstance(b, (list, tuple)):
                    raise EvalError(f"'{op.replace('_', ' ')}' expects a list, got {type(b).__name__}")
                found = a in b
                return found if op == "in" else not found
            if a is None or b is None:
                raise EvalError(f"cannot compare null with {op}")
            try:
                return _ORDER[op](a, b)
            except TypeError as e:
                raise EvalError(f"cannot compare {type(a).__name__} {op} {type(b).__name__}") from e
    raise EvalError(f"unknown node {node!r}")


def _times(a: Any, b: Any) -> tuple[Any, Any]:
    """Effects store datetimes as ISO strings, and `now()` is a datetime: when one side is a
    datetime, an ISO string on the other side is read as one. Anything else fails closed."""
    from datetime import datetime, timezone
    def parse(s: str) -> datetime:
        try:
            t = datetime.fromisoformat(s)
        except ValueError:
            raise EvalError(f"cannot compare a time with {s!r}") from None
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    if isinstance(a, datetime) and isinstance(b, str):
        return a, parse(b)
    if isinstance(b, datetime) and isinstance(a, str):
        return parse(a), b
    return a, b


def _truth(v: Any) -> bool:
    # Only booleans are truthy/falsy. Null is an error, so `not target.locked` on a missing
    # `locked` fails the check instead of allowing it (fail closed).
    if isinstance(v, bool):
        return v
    raise EvalError(f"expected a boolean, got {'null' if v is None else type(v).__name__}")
