"""Export a declaration's model level to TLA+, for TLC (ADR-0043).

The model starts from one fixture at a time, as an instance (a function from field name to
value): no step or invariant reads another instance, so the instances are independent. It takes a
step whenever an actor (one per role, as the harness names them) may take an action on an
instance with some param values: the actor rules, the matrix cell for the actor's role, the
preconditions, and every `set` effect evaluating. Invariants are checked on every state, with
no guard: a step that breaks one is the finding. Kernel calls and handoffs are outbox events,
outside the state.

Values are tagged, `<<"s", "x">>`, `<<"i", 3>>`, `<<"b", TRUE>>`, `<<"l", <<...>>>>`,
`<<"r", record>>`, `<<"n">>` (null) and `<<"e">>` (an evaluation error), so TLC never compares two
values of different types, and the check language's fail-closed rules hold: an operator on the
wrong type gives `E`, and a check passes only when it gives `<<"b", TRUE>>`.

Creating actions are steps too: each created type gets one fresh id (`new-<Object>`), the empty
world is one more start, and a creating step runs only from it, making one object (its declared
params, its initial state, its `set` effects), so a run still follows one object. A creating
param no expression reads gets one value. The `system` actor a handoff acts as is in the model
when an action is for it.

A link path reads the linked objects from their fixtures, a constant (`Fix_<Object>`): `target.l`
is the linked object or null, a list of them for a link to many. That is sound only for what no
modeled action changes, so a field read through a link must be one no action sets; then the
instances stay independent.

Time is the harness's clock, frozen (replay runs on the same one): `now()` is that instant, an
effect stores it as its ISO string, and every ISO time the model can hold has its offset
(`Secs`), for comparisons, and its whole days (`Days`), for `days_since`; a time that is not a
whole number of days from the clock gives `days_since` an error value, failing closed.

Left out of the model, and named in `Export.left_out`: actions whose object has no matrix, a
link path to a field some action changes (unless the model is joint) or to a field of many,
`new.` on a non-creating action, an unknown function, a non-integer number, or a param of a type the model
cannot enumerate, an action no actor of the model may take, and an operation's step, a reaction or a timer
that takes an action with approvals.

Approvals (ADR-0066 §2) are counted in `appr`: who approved which action on which object, with which params,
and the roles it counted for. A call that does not complete them only adds to it; the one that does takes the
step. Any step on the object empties it, so approvals of one call at a time per object reach every state that
more would (`_approved_step`). `within` is not modeled: an approval that runs out is given again, so
time only takes approvals away. Where an action needs several people of one role, the model has as many.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..decl.models import ActorRule, ByRole, Deny, Domain, RuleCheck, Target
from ..decl.rules import covering
from ..expr import parse
from ..expr.ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Not, Path
from ..harness.world import world_actors

KERNEL = "external:kernel"
INTS = (0, 1, 2, 7, 30, 100, 1000, 10000)
STRS = ("x", "example", "")
DATES = ("2026-01-01T00:00:00+00:00", "2025-11-02T00:00:00+00:00")   # the clock, and 60 days before
BOUND = 1_000_000

PRELUDE = r"""
N == <<"n">>
E == <<"e">>
S(x) == <<"s", x>>
I(x) == <<"i", x>>
B(x) == <<"b", x>>
L(x) == <<"l", x>>
R(x) == <<"r", x>>
Tag(v) == v[1]
Get(r, f) == IF f \in DOMAIN r THEN r[f] ELSE N
Attr(v, f) == IF Tag(v) = "e" THEN E ELSE IF Tag(v) = "r" THEN Get(v[2], f) ELSE N
Num(v) == IF Tag(v) = "b" THEN (IF v[2] THEN 1 ELSE 0) ELSE v[2]
Eq(a, b) == IF Tag(a) = Tag(b) THEN a = b
            ELSE IF {Tag(a), Tag(b)} = {"b", "i"} THEN Num(a) = Num(b) ELSE FALSE
T(x) == <<"t", x>>
IsTime(v) == Tag(v) = "t" \/ (Tag(v) = "s" /\ v[2] \in DOMAIN Secs)
Sec(v) == IF Tag(v) = "t" THEN v[2] ELSE Secs[v[2]]
OneTime(a, b) == (Tag(a) = "t") # (Tag(b) = "t")
TimeEq(a, b) == IF Tag(a) = "s" \/ Tag(b) = "s" THEN (IF IsTime(a) /\ IsTime(b) THEN B(Sec(a) = Sec(b)) ELSE E)
                ELSE B(FALSE)
OpEq(a, b) == IF Tag(a) = "e" \/ Tag(b) = "e" THEN E ELSE IF OneTime(a, b) THEN TimeEq(a, b) ELSE B(Eq(a, b))
OpNe(a, b) == IF Tag(a) = "e" \/ Tag(b) = "e" THEN E ELSE IF OneTime(a, b) THEN (LET r == TimeEq(a, b) IN IF Tag(r) = "b" THEN B(~r[2]) ELSE r)
              ELSE B(~Eq(a, b))
Mem(a, l) == \E k \in 1..Len(l[2]) : Eq(a, l[2][k])
OpIn(a, l) == IF Tag(a) = "e" \/ Tag(l) # "l" THEN E ELSE B(Mem(a, l))
OpNotIn(a, l) == IF Tag(a) = "e" \/ Tag(l) # "l" THEN E ELSE B(~Mem(a, l))
Ord(a, b) == Tag(a) \in {"i", "b"} /\ Tag(b) \in {"i", "b"}
TOrd(a, b) == (Tag(a) = "t" \/ Tag(b) = "t") /\ IsTime(a) /\ IsTime(b)
OpLt(a, b) == IF Ord(a, b) THEN B(Num(a) < Num(b)) ELSE IF TOrd(a, b) THEN B(Sec(a) < Sec(b)) ELSE E
OpLe(a, b) == IF Ord(a, b) THEN B(Num(a) <= Num(b)) ELSE IF TOrd(a, b) THEN B(Sec(a) <= Sec(b)) ELSE E
OpGt(a, b) == IF Ord(a, b) THEN B(Num(a) > Num(b)) ELSE IF TOrd(a, b) THEN B(Sec(a) > Sec(b)) ELSE E
OpGe(a, b) == IF Ord(a, b) THEN B(Num(a) >= Num(b)) ELSE IF TOrd(a, b) THEN B(Sec(a) >= Sec(b)) ELSE E
DaysSince(v) == IF Tag(v) = "n" THEN N ELSE IF Tag(v) = "t" THEN I(0)
                ELSE IF Tag(v) = "s" /\ v[2] \in DOMAIN Days THEN I(Days[v[2]]) ELSE E
Store(v) == IF Tag(v) = "t" THEN S(NowIso) ELSE v
IsInt(v) == Tag(v) = "i"
OpAdd(a, b) == IF Tag(a) = "s" /\ Tag(b) \in {"s", "i"} THEN S(a[2] \o (IF Tag(b) = "i" THEN ToString(b[2]) ELSE b[2]))
               ELSE IF Tag(b) = "s" /\ Tag(a) = "i" THEN S(ToString(a[2]) \o b[2])
               ELSE IF IsInt(a) /\ IsInt(b) THEN I(a[2] + b[2]) ELSE E
OpSub(a, b) == IF IsInt(a) /\ IsInt(b) THEN I(a[2] - b[2]) ELSE E
OpMul(a, b) == IF IsInt(a) /\ IsInt(b) THEN I(a[2] * b[2]) ELSE E
OpNeg(a) == IF IsInt(a) THEN I(-a[2]) ELSE E
OpNot(a) == IF Tag(a) = "b" THEN B(~a[2]) ELSE E
OpAnd(a, b) == IF Tag(a) # "b" THEN E ELSE IF ~a[2] THEN B(FALSE) ELSE IF Tag(b) # "b" THEN E ELSE b
OpOr(a, b) == IF Tag(a) # "b" THEN E ELSE IF a[2] THEN B(TRUE) ELSE IF Tag(b) # "b" THEN E ELSE b
OpExists(a) == IF Tag(a) = "e" THEN E ELSE B(Tag(a) # "n")
LinkTo(F, ids, x) == IF Tag(x) = "s" /\ x[2] \in ids /\ x[2] \in DOMAIN F THEN R(F[x[2]]) ELSE N
Kept(x) == Tag(x) # "n"
LinkOne(F, ids, v) == IF Tag(v) = "e" THEN E ELSE LinkTo(F, ids, v)
LinkMany(F, ids, v) == IF Tag(v) = "l" THEN L(SelectSeq([k \in 1..Len(v[2]) |-> LinkTo(F, ids, v[2][k])], Kept))
                  ELSE IF Tag(v) = "n" THEN N ELSE E
LinkWhole(F, ids, v) == IF Tag(v) = "l" /\ \E k \in 1..Len(v[2]) : v[2][k][2] \notin (ids \cap DOMAIN F) THEN E ELSE LinkMany(F, ids, v)
OpCount(a) == IF Tag(a) = "n" THEN I(0) ELSE IF Tag(a) \in {"l", "s"} THEN I(Len(a[2]))
              ELSE IF Tag(a) = "r" THEN I(Cardinality(DOMAIN a[2])) ELSE E
Pass(v) == v = B(TRUE)
Preds(l, P(_)) == [k \in 1..Len(l[2]) |-> P(l[2][k])]
NotBool(v) == Tag(v) # "b"
OpAll(l, P(_)) == IF Tag(l) # "l" THEN E ELSE LET s == Preds(l, P) IN
                  IF \E k \in 1..Len(s) : NotBool(s[k]) /\ \A j \in 1..(k - 1) : s[j] # B(FALSE) THEN E
                  ELSE B(\A k \in 1..Len(s) : s[k] = B(TRUE))
OpAny(l, P(_)) == IF Tag(l) # "l" THEN E ELSE LET s == Preds(l, P) IN
                  IF \E k \in 1..Len(s) : NotBool(s[k]) /\ \A j \in 1..(k - 1) : s[j] # B(TRUE) THEN E
                  ELSE B(\E k \in 1..Len(s) : s[k] = B(TRUE))
OpCountP(l, P(_)) == IF Tag(l) # "l" THEN E ELSE LET s == Preds(l, P) IN
                     IF \E k \in 1..Len(s) : NotBool(s[k]) THEN E
                     ELSE I(Cardinality({k \in 1..Len(s) : s[k] = B(TRUE)}))
RECURSIVE SumFrom(_, _)
SumFrom(s, k) == IF k > Len(s) THEN I(0) ELSE IF IsInt(s[k]) THEN OpAdd(s[k], SumFrom(s, k + 1)) ELSE E
Again(l, k) == Tag(l[2][k]) = "r" /\ \E j \in 1..(k - 1) : Tag(l[2][j]) = "r" /\ Get(l[2][j][2], "id") = Get(l[2][k][2], "id")
SumOf(l, Val(_), P(_), once) == IF Tag(l) # "l" THEN E ELSE LET s == Preds(l, P) IN
                          SumFrom([k \in 1..Len(l[2]) |-> IF once /\ Again(l, k) THEN I(0) ELSE IF NotBool(s[k]) THEN E
                                   ELSE IF s[k] = B(FALSE) THEN I(0) ELSE Val(l[2][k])], 1)
OpSum(l, Val(_), P(_)) == SumOf(l, Val, P, TRUE)
OpSumEach(l, Val(_), P(_)) == SumOf(l, Val, P, FALSE)
Names(r, l, sid) == LET v == Get(r, l) IN v = sid \/ (Tag(v) = "l" /\ \E k \in 1..Len(v[2]) : v[2][k] = sid)
Ids(v) == [k \in 1..Len(v[2]) |-> IF Tag(v[2][k]) = "r" THEN Get(v[2][k][2], "id")[2] ELSE v[2][k][2]]
IdsOnly(v) == IF Tag(v) = "l" /\ \E k \in 1..Len(v[2]) : Tag(v[2][k]) \notin {"r", "s"} THEN E ELSE v
IdsWhole(there, v) == IF Tag(v) = "l" /\ \E k \in 1..Len(v[2]) : Ids(v)[k] \notin there THEN E ELSE v
Refs(F, ids, l, sid) == IF Tag(sid) # "s" THEN L(<<>>)
                        ELSE LET sel == SelectSeq(ids, LAMBDA x : x \in DOMAIN F /\ Names(F[x], l, sid))
                             IN L([k \in 1..Len(sel) |-> R(F[sel[k]])])
RefsOf(F, ids, l, v) == IF Tag(v) = "r" /\ Tag(Get(v[2], "id")) = "s" THEN Refs(F, ids, l, Get(v[2], "id")) ELSE E
"""


class Unsupported(Exception):
    """A construct the model does not cover yet; the action using it is left out. With `gap`, the
    construct is one the exporter has not built (not a property of this declaration's world): the
    element left out for it writes a `left-out` signal with the coordinate `tla:<gap>` (`_left`,
    ADR-0063 §1)."""

    def __init__(self, message: str, gap: str | None = None):
        super().__init__(message)
        self.gap = gap


def _left(left_out: dict[str, str], element: str, e: Unsupported) -> None:
    """Leave `element` out for `e`, and write the exporter's own gap as a signal, the element as
    its local place (ADR-0063 §1)."""
    left_out[element] = f"it uses {e}"
    if e.gap is not None:
        from ..gaps import record as gap_signal
        gap_signal("left-out", f"tla:{e.gap}", element)


@dataclass
class Export:
    module: str                       # the TLA+ module text
    cfg: str                          # the TLC configuration
    name: str                         # the module name
    left_out: dict[str, str] = field(default_factory=dict)    # action → why it is not modeled
    actors: dict[str, str] = field(default_factory=dict)      # role → the actor's id
    steps: list[str] = field(default_factory=list)            # the modeled TLA+ step operators
    origin: dict[str, str] = field(default_factory=dict)     # step operator → the element it models


# -- values ------------------------------------------------------------------------------------
_SAFE = re.compile(r"[A-Za-z0-9 _.:@<>/+\-=,;()\[\]{}!?#$%&*|~^']*")


def tla_str(s: str) -> str:
    """A TLA+ string literal. Text TLC may not read (quotes, backslashes, non-ASCII) becomes
    `u:` and its UTF-8 bytes in hex, which keeps equality, the only thing strings are used for."""
    if _SAFE.fullmatch(s):
        return f'"{s}"'
    return '"u:' + s.encode().hex() + '"'


MOST = 2 ** 31 - 1        # TLC's whole numbers are 32 bits


def value(v: Any) -> str:
    """A Python value as a tagged TLA+ value."""
    if v is None:
        return "N"
    if isinstance(v, bool):
        return f"B({'TRUE' if v else 'FALSE'})"
    if isinstance(v, (int, float)) and abs(v) > MOST and v == v // 1:
        raise Unsupported(f"a number over {MOST}, which TLC cannot hold", gap="large-number")
    if isinstance(v, int):
        return f"I({v})"
    if isinstance(v, float):
        if v.is_integer():
            return f"I({int(v)})"
        raise Unsupported(f"the non-integer number {v}", gap="non-integer-number")
    if isinstance(v, str):
        return f"S({tla_str(v)})"
    if isinstance(v, (list, tuple)):
        return "L(<<" + ", ".join(value(x) for x in v) + ">>)"
    if isinstance(v, dict):
        return "R(" + record({k: value(x) for k, x in v.items()}) + ")"
    raise Unsupported(f"the value {v!r}", gap="value-type")


def record(fields: dict[str, str]) -> str:
    """A function from field name to (already rendered) value."""
    if not fields:
        return "[f \\in {} |-> N]"
    return "(" + " @@ ".join(f"({tla_str(k)} :> {v})" for k, v in sorted(fields.items())) + ")"


def ident(*parts: str) -> str:
    return "_".join(re.sub(r"[^A-Za-z0-9]", "_", p) for p in parts)


# -- expressions -------------------------------------------------------------------------------
class Expr:
    """Translate a check expression for one action (or invariant) on one object type."""

    def __init__(self, d: Domain, obj: str, actor: str, params: dict[str, str], joint: bool = False,
                 bound: dict[str, str] | None = None, objvar: str = "obj", old: str | None = None,
                 kinds: dict[str, str | None] | None = None):
        self.d, self.obj, self.actor, self.params = d, obj, actor, params
        self.links = {n for n, l in d.links.items() if l.from_ == obj}
        # The joint model (ADR-0060 §3) holds every object in `obj`: a link reads the live object,
        # and referrers() and the quantifiers can be modeled.
        self.joint = joint
        self.bound = dict(bound or {})
        self.kinds = dict(kinds or {})          # the object type of each bound item, or None for plain data
        # The function of objects a link or referrers() reads (`obj`, or an operator's argument),
        # and, in a reaction's `when`, the record `old` names (ADR-0061 §2).
        self.objvar, self.old = objvar, old

    def __call__(self, src: str) -> str:
        return self.node(parse(src))

    def node(self, n: Any) -> str:
        match n:
            case Literal(v):
                return value(v)
            case ListLit(items):
                return "L(<<" + ", ".join(self.node(i) for i in items) + ">>)"
            case Path(root, attrs):
                return self.path(root, attrs)
            case Not(x):
                return f"OpNot({self.node(x)})"
            case Neg(x):
                return f"OpNeg({self.node(x)})"
            case Logical(op, a, b):
                return f"Op{'And' if op == 'and' else 'Or'}({self.node(a)}, {self.node(b)})"
            case Arith(op, a, b):
                return f"Op{ {'+': 'Add', '-': 'Sub', '*': 'Mul'}[op] }({self.node(a)}, {self.node(b)})"
            case Compare(op, a, b):
                name = {"==": "Eq", "!=": "Ne", "<": "Lt", "<=": "Le", ">": "Gt", ">=": "Ge",
                        "in": "In", "not_in": "NotIn"}[op]
                return f"Op{name}({self.node(a)}, {self.node(b)})"
            case Call(name, args) if name in ("exists", "count") and len(args) == 1:
                return f"Op{name.capitalize()}({self.node(args[0])})"
            case Call("now", []):
                return "T(0)"                                # the harness's clock, frozen
            case Call("days_since", [x]):
                return f"DaysSince({self.node(x)})"
            case Call(name, args) if self.joint and (name in ("all", "any", "sum") or (name == "count" and len(args) == 3)):
                from ..decl.validate import _item_type
                from ..expr.eval import bound_name
                b = bound_name(n)
                if b is None:
                    raise Unsupported(f"the quantifier {name}() without a bare name", gap="quantifier-not-bare")
                var, kind = f"q_{ident(b)}_{len(self.bound)}", _item_type(self.d, args[0], self.obj, self.kinds)
                sub = Expr(self.d, self.obj, self.actor, self.params, self.joint, {**self.bound, b: var},
                           self.objvar, self.old, {**self.kinds, b: kind})
                op = {"all": "OpAll", "any": "OpAny", "count": "OpCountP", "sum": "OpSum"}[name]
                xs = self.node(args[0])                    # over a many-link: an error when an object is not there
                if kind is not None and xs.startswith("LinkMany("):
                    xs = f"LinkWhole({xs[len('LinkMany('):]}"
                if name == "sum":
                    p = sub.node(args[3]) if len(args) == 4 else "B(TRUE)"
                    each = "Each" if isinstance(args[0], ListLit) else ""        # of a list written out, each item is added (`_sum`)
                    return f"OpSum{each}({xs}, LAMBDA {var} : {sub.node(args[2])}, LAMBDA {var} : {p})"
                return f"{op}({xs}, LAMBDA {var} : {sub.node(args[2])})"
            case Call("referrers", [Literal(link), *of]) if self.joint and isinstance(link, str) and link in self.d.links and len(of) < 2:
                src = self.d.links[link].from_
                if not any(src in fx for fx in self.d.world.fixtures) and \
                        not any(a.creates == src for a in self.d.actions.values()):
                    raise Unsupported(f"referrers('{link}'), with no {src} in the model")
                refs = f"({self.objvar}, Seq_{ident(src)}, {tla_str(link)}, "
                if not of:
                    return f"Refs{refs}Get(o, \"id\"))"
                from ..decl.validate import _object_type
                if _object_type(self.d, of[0], self.obj, self.kinds) != self.d.links[link].to:
                    raise Unsupported(f"referrers('{link}', …) of what is not one {self.d.links[link].to}", gap="referrers-of-another")
                return f"RefsOf{refs}{'R(o)' if of[0] == Path('target', ()) else self.node(of[0])})"
            case Call(name, _):
                raise Unsupported(f"the function {name}()", gap=f"function:{name}")
        raise Unsupported(f"the expression {n!r}", gap=f"expression:{type(n).__name__}")

    def path(self, root: str, attrs: tuple[str, ...]) -> str:
        if root == "new" and self.old is not None:
            root = "target"                             # a reaction's `when`: `new` is the changed object
        if root == "old" and self.old is not None:
            if attrs and attrs[0] in self.links:
                raise Unsupported(f"the path old.{'.'.join(attrs)} (a link of the state before)", gap="old-link-path")
            return self.walk(f"R({self.old})", None, attrs, root)
        if root in self.bound:                          # an item a quantifier binds
            if self.kinds.get(root) is None and any(a in self.d.links for a in attrs):    # an object, of a type not known here
                raise Unsupported(f"the path {root}.{'.'.join(attrs)} (a link of a bound item)", gap="bound-item-link-path")
            return self.walk(self.bound[root], self.kinds.get(root), attrs, root)
        if root == "target":
            if not attrs:
                raise Unsupported("the whole target", gap="whole-target")
            return self.walk("R(o)", self.obj, attrs, root)
        if root == "actor":
            return self.walk(self.actor, None, attrs, root)
        if root == "params":
            if not attrs:
                raise Unsupported("the whole params", gap="whole-params")
            if attrs[0] not in self.params:
                return "N"                                # an undeclared or optional param is null
            return self.walk(self.params[attrs[0]], None, attrs[1:], root)
        raise Unsupported(f"the root {root}")

    def walk(self, out: str, kind: str | None, attrs: tuple[str, ...], root: str) -> str:
        """The value at `attrs`, from a value `out` that is an object of the type `kind` (None: plain
        data). A link leads to the object it names, as in `ObjectView`. In the joint model that is the
        live object. Otherwise it is the fixture, a constant (`Fix_<type>`), which is sound only for what
        no modeled action changes: a field or a link read through a link must be one no action sets, so
        that the instances stay independent (ADR-0043)."""
        for k, a in enumerate(attrs):
            if k and kind is not None and not self.joint and a in changed_fields(self.d).get(kind, set()):
                raise Unsupported(f"the link path {root}.{'.'.join(attrs)} (a field that changes)", gap="link-path-changing")
            lk = self.d.links.get(a)
            if kind is None or lk is None or lk.from_ != kind:
                out, kind = f"Attr({out}, {tla_str(a)})", None
                continue
            got = f"Get(o, {tla_str(a)})" if out == "R(o)" else f"Attr({out}, {tla_str(a)})"
            src = f"Fix_{ident(lk.to)}"               # and the ids of the objects of the type it leads to
            if self.joint:
                src = f"{self.objvar}, " + (f"Ids_{ident(lk.to)}" if _ids(self.d, lk.to) else "{}")
            else:
                src += f", DOMAIN {src}"
            if lk.cardinality.endswith("-to-many"):
                if k + 1 < len(attrs):
                    raise Unsupported(f"the link path {root}.{'.'.join(attrs)} (a field of many)", gap="link-path-many")
                return f"LinkMany({src}, {got})"
            out, kind = f"LinkOne({src}, {got})", lk.to
        return out


def changed_fields(d: Domain) -> dict[str, set[str]]:
    """Fields some modeled action may change, per object type: `set` effects and the state field
    of a type whose matrix moves. A created object is new, not a change to a fixture."""
    out: dict[str, set[str]] = {}
    for a in d.actions.values():
        if a.creates is not None or a.object_type is None:
            continue
        f = out.setdefault(a.object_type, set())
        for e in a.effects:
            for key in (e.set or {}):
                f.add(key.split(".", 1)[1].split(".")[0] if key.startswith("target.") else key)
        tr = d.transitions.get(a.object_type)
        if tr is not None:
            f.add(tr.field)
    return out


# -- the module --------------------------------------------------------------------------------
def _candidates(d: Domain, spec: Any, actor_ids: list[str], joint: bool = False) -> list[Any]:
    if spec.ref is not None:         # in the joint model, also the object of that type the model can make
        return [data["id"] for fx in d.world.fixtures for obj, data in fx.items() if obj == spec.ref] + \
            ([f"new-{spec.ref}"] if joint and any(a.creates == spec.ref for a in d.actions.values()) else [])
    if spec.enum:
        return list(spec.enum)
    t = spec.type or "string"
    if t in ("integer", "number"):
        return list(INTS)
    return {"boolean": [True, False], "datetime": list(DATES), "string": list(STRS) + actor_ids}[t]


def _values(d: Domain, params: dict[str, Any], actor_ids: list[str], joint: bool, one: Any, asked: set[str]) -> dict[str, list[Any]]:
    """The values to try for each param. An optional param is also left out (null): only that where nothing the
    model reads asks for it (`asked`), or it has no value to take. A param in `one` gets a single value."""
    out = {}
    for p, s in params.items():
        vals = _candidates(d, s, actor_ids, joint)
        if not vals and not s.optional:
            raise Unsupported(f"the param {p} with no candidate value")
        if p in one:
            vals = [] if s.optional else vals[:1]
        if s.optional and p not in asked:
            vals = []
        if s.many and vals and p not in one:              # a list: of each value alone, of all of them, and of none
            vals = [*([v] for v in vals), *([vals] if len(vals) > 1 else []), []]
        elif s.many:
            vals = [[v] for v in vals]
        out[p] = ([None] if s.optional else []) + vals
    return out


def tried(d: Domain, a: Any, actor_ids: list[str], joint: bool) -> dict[str, list[Any]]:
    """The values the model tries for each param of an action (None: left out). Where nothing the model reads
    asks for it, one value stands for all. The harness's wider search tries the same ones."""
    if a.creates is not None:
        read = _reads(d, a.creates, a, joint)
        return _values(d, dict(a.params), actor_ids, joint, set(a.params) - read, read)
    return _values(d, dict(a.params), actor_ids, joint, _unread_params(d, a) | _unused_params(d, a), _asked(d, a))


def tried_in_operation(d: Domain, op: Any, actor_ids: list[str], joint: bool = True) -> dict[str, list[Any]]:
    """The same, for the params an operation is started with."""
    text = " ".join(x or "" for s in op.steps for x in (s.target, *s.params.values(), s.for_each, s.from_))
    return _values(d, dict(op.params), actor_ids, joint, set(), {p for p in op.params if re.search(rf"\bparams\.{p}\b", text)})


def _made_first(d: Domain, required: dict[str, Any], pvars: dict[str, str], cands: dict[str, list[Any]]) -> list[str]:
    """The guards that keep a `ref` param from naming an object the model has not made yet."""
    out = []
    for p, s in required.items():
        for v in cands[p]:
            if s.ref is not None and f"new-{s.ref}" in (v if isinstance(v, list) else [v]):
                out.append(f"({pvars[p]} # {value(v)} \\/ {tla_str(f'new-{s.ref}')} \\in DOMAIN obj)")
    return out


def _ids(d: Domain, obj: str) -> list[str]:
    """The ids of a type's objects in the model: its fixtures, and the one a creating action makes."""
    return [data["id"] for fx in d.world.fixtures for o, data in fx.items() if o == obj] + \
        ([f"new-{obj}"] if any(a.creates == obj for a in d.actions.values()) else [])


def _key(d: Domain, rid: str, r: Any) -> str:
    """A reservation's key, of an object `o`. A key that ends on an object is its id (ADR-0062 §2). A claim
    stays on the key it was made with, and the model works the key out again in each state, so a key read
    through a link must not be able to change there."""
    from ..expr import paths_read
    n = parse(r.key)
    for path in paths_read(n):
        kind: str | None = r.on if path.root == "target" else None
        for k, a in enumerate(path.attrs):
            lk = d.links.get(a)
            link = kind is not None and lk is not None and lk.from_ == kind
            if k and kind is not None and (link or a in changed_fields(d).get(kind, set())):
                raise Unsupported(f"the key of the reservation {rid} (a link of a linked object, or a field of it "
                                  "that changes)", gap="reservation-key-path")
            kind = lk.to if link else None
    if isinstance(n, Path) and n.root == "target" and len(n.attrs) == 1:
        own = f"Get(o, {tla_str(n.attrs[0])})"
        if kind is None:
            return own
        there = " \\cup ".join(f"{{{tla_str(i)}}}" for i in _ids(d, kind)) or "{}"     # an object not there is no key
        return f"(IF Tag({own}) = \"s\" /\\ {own}[2] \\in ({there}) \\cap DOMAIN obj THEN {own} ELSE N)"
    return Expr(d, r.on, "N", {}, True)(r.key)


def model_actors(d: Domain) -> dict[str, Any]:
    """The harness's actors, and the `system` actor a handoff acts as when an action is for it
    (a receiving domain's creating action, such as Delivery's `request_delivery`)."""
    from ..types import Actor
    actors = dict(world_actors(d))
    if any((r.role if isinstance(r, ActorRule) else r) == "system" for a in d.actions.values() for r in a.actor):
        actors["system"] = Actor("handoff:model", "system", ("system",))
    used, taken = {a.id for a in actors.values()}, {ident(r) for r in [*d.roles, *actors]}
    for role, need in _people_needed(d).items():
        ids = iter([*(d.world.actors.get(role) or []), *(f"{role}-{k}" for k in range(1, need + len(used) + 1))])
        for k in range(2, need + 1):
            who = next(i for i in ids if i not in used)
            used.add(who)
            key = f"{role}~{k}"
            while ident(key) in taken:           # the module names a role's operators by its letters and digits alone
                key += "~"
            taken.add(ident(key))
            actors[key] = Actor(who, "person", (role,))
    return actors


def _people_needed(d: Domain) -> dict[str, int]:
    """How many people of each role the approvals need. A check that reads the actor's id can turn one away each time
    it does (the author does not approve), so there is one more for each, and the world's own names are all there."""
    out: dict[str, int] = {}
    rules = [r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck)]
    first = [(d.world.actors.get(r) or [None])[0] for r in d.roles]
    for a in d.actions.values():
        spec = a.approvals
        if spec is None:
            continue
        texts = [p.check for p in a.preconditions] + [r.where for r in a.actor if isinstance(r, ActorRule) and r.where] + rules
        apart = len(re.findall(r"\bactor\.(?:id|principal)\b", " ".join(texts)))
        for role in dict.fromkeys([*([spec.from_role] if spec.from_role else []), *(spec.from_each or [])]):
            named = d.world.actors.get(role) or []
            need = (spec.count or 1 if role == spec.from_role else 1) + apart
            if apart:
                need = max(need, len(named))
            if named and first.count(named[0]) > 1:            # the one person of two roles approves for one of them
                need += 1
            out[role] = max(out.get(role, 1), need)
    return out


def export(d: Domain, name: str | None = None, bound: int = BOUND, whole: Domain | None = None) -> Export:
    """`whole` is the declaration `d` was cut from (`cut.py`): the part has its people, is joint where it is, and its
    rules cover the same moves, whichever effects were cut."""
    from ..harness.joint import is_joint
    joint = is_joint(whole or d)
    mod = name or ident("Toprope", d.domain)
    actors = model_actors(whole or d)
    ids = sorted({a.id for a in actors.values() if a.kind == "person"})
    out = Export(module="", cfg="", name=mod, actors={r: a.id for r, a in actors.items()})

    instances: dict[str, list[tuple[str, dict[str, str]]]] = {}
    for fx in d.world.fixtures:
        for obj, data in fx.items():
            o = d.objects.get(obj)
            if o is None:
                continue
            names = set(o.properties) | {n for n, l in d.links.items() if l.from_ == obj}
            tr = d.transitions.get(obj)
            if tr is not None:
                names.add(tr.field)
            try:
                fields = {k: value(data.get(k)) for k in sorted(names)}
                fields["id"] = value(data["id"])
            except Unsupported as e:   # the world itself cannot be modeled: nothing here is checked
                raise Unsupported(f"the world's {obj} {data.get('id')}: {e}", e.gap) from None
            instances.setdefault(obj, []).append((data["id"], fields))

    # Creation: one fresh id per created type. A creating step runs only from the empty world and
    # makes one object, so a run follows one created object, as a fixture run follows one fixture.
    fresh = {a.creates: f"new-{a.creates}" for a in d.actions.values()
             if a.creates is not None and a.creates in d.objects}
    # The joint model (ADR-0060 §3) adds each operation's run, and for a cross invariant with
    # `within`, how many settled states in a row broke it before this one, per object.
    modeled = sorted(set(instances) | set(fresh))
    ids_of = {obj: [i for i, _ in instances.get(obj, [])] + ([fresh[obj]] if obj in fresh else []) for obj in modeled}
    lag_keys = [(inv.id, i) for inv in d.invariants if inv.scope == "cross" and (inv.within or 0) > 0
                for i in ids_of.get(inv.on, [])]
    sysmoves = joint and bool(d.reactions or d.timers)      # reactions queued, timers fired (ADR-0061 §2)
    names = ["obj", "last"] + (["runs"] if d.operations else []) + (["lag"] if lag_keys else []) + \
        (["pending", "fired"] if sysmoves else [])
    counted = any(a.approvals is not None for a in d.actions.values())
    if counted:
        names.append("appr")
    lines = [f"---- MODULE {mod} ----", "EXTENDS Integers, Sequences, FiniteSets, TLC",
             f"VARIABLES {', '.join(names)}", f"vars == <<{', '.join(names)}>>",
             # What tells two states apart: not `last`, which only names the move for a trace. Nothing reads it.
             f"View == <<{', '.join(n for n in names if n != 'last')}>>", *_time_tables(d), PRELUDE]
    for obj in modeled:
        ids_ = ids_of[obj]
        lines.append(f"Ids_{ident(obj)} == {{{', '.join(tla_str(i) for i in ids_)}}}")
        lines.append(f"Seq_{ident(obj)} == <<{', '.join(tla_str(i) for i in ids_)}>>")
    for to in sorted({l.to for l in d.links.values()}):
        fx = instances.get(to, [])
        fix = " @@ ".join(f"({tla_str(i)} :> {record(f)})" for i, f in fx) if fx else "[x \\in {} |-> N]"
        lines.append(f"Fix_{ident(to)} == {fix}")
        if to not in modeled:
            lines.append(f"Ids_{ident(to)} == {{}}")
    for role, a in sorted(actors.items()):
        env = {"id": value(a.id), "kind": value(a.kind), "roles": value(list(a.roles)),
               "role": value(a.roles[0] if a.roles else None)}
        env["principal"] = value({"id": a.id, "kind": a.kind, "roles": list(a.roles), "role": a.roles[0]})
        lines.append(f"Actor_{ident(role)} == R({record(env)})")

    # One fixture per run of the model: no step or invariant reads another instance (link paths
    # are left out, a `ref` param is only an id), so the instances are independent, and checking
    # each alone reaches the same states as checking them together, in a sum, not a product.
    # The joint model starts from every fixture at once (ADR-0060 §3).
    every = [f"({tla_str(i)} :> {record(f)})" for insts in instances.values() for i, f in insts]
    if joint:
        starts = [" @@ ".join(every) if every else "[x \\in {} |-> N]"]
    else:
        starts = list(every)
        if fresh or not starts:
            starts.append("[x \\in {} |-> N]")                  # the empty world, where creation starts
    init = "\n          \\/ ".join(f"obj = {x}" for x in starts)
    extra_init = []
    if d.operations:
        lines.append('IdleRun == [status |-> "idle", step |-> 0, tries |-> 0, items |-> {}, params |-> [x \\in {} |-> N]]')
        lines.append("Settled == \\A r \\in DOMAIN runs : runs[r].status # \"running\"")
        extra_init.append(f"runs = [r \\in {{{', '.join(tla_str(o) for o in sorted(d.operations))}}} |-> IdleRun]")
    else:
        lines.append("Settled == TRUE")
    if lag_keys:
        extra_init.append(f"lag = [k \\in {{{', '.join(tla_str(f'{a}:{b}') for a, b in lag_keys)}}} |-> 0]")
    reactions, timers = {}, {}
    if sysmoves:
        extra_init += ["pending = {}", "fired = {}"]
        reactions, timers = _queued(d, modeled, lines, out.left_out)
    if counted:
        extra_init.append("appr = {}")
        lines.append("Reset(i) == appr' = {x \\in appr : x[1] # i}")       # any step on an object resets its approvals
    lines.append("Same == UNCHANGED " + ("<<obj, appr>>" if counted else "obj"))
    lines.append(f"Init == /\\ \\/ {init}\n        /\\ last = <<\"init\">>" +
                 "".join(f"\n        /\\ {x}" for x in extra_init))
    # Every step keeps the runs it does not move, and counts the settled states that broke a
    # cross invariant with `within`, in the state it leaves.
    post = (["lag' = NextLag"] if lag_keys else []) + \
        (["pending' = pending \\cup Trig(obj, obj')", "fired' = Rearm(obj', fired)"] if sysmoves else [])
    keep = (["UNCHANGED runs"] if d.operations else []) + post

    # Reservations (ADR-0062 §2): a key's claims are the `on` objects in `while_in` whose key it is;
    # an action's guard reads them. A key closed by a `blocks` action is not modeled.
    for rid, r in sorted(d.reservations.items()):
        tr_on = d.transitions.get(r.on)
        if r.on not in modeled or tr_on is None:
            continue
        key_expr = _key(d, rid, r)
        q = ident(rid)
        lines.append(f"Key_{q}(o) == {key_expr}")
        lines.append(f"Holders_{q}(k) == {{x \\in Ids_{ident(r.on)} \\cap DOMAIN obj : "
                     f"Get(obj[x], {tla_str(tr_on.field)}) \\in {{{', '.join(f'S({tla_str(w)})' for w in r.while_in)}}} "
                     f"/\\ Tag(k) = \"s\" /\\ k # {value('')} /\\ Key_{q}(obj[x]) = k}}")      # a null key holds nothing
        if r.blocks:
            out.left_out[f"reservation {rid}"] = "its claims and blocks are modeled; a key closed by a blocks action is not"
            from ..gaps import record as gap_signal
            gap_signal("left-out", "tla:reservation-closed-key", f"reservation {rid}")

    # Invariants first: a step reads NextLag, which reads them (TLA+ defines before use).
    invs = []
    lag_defs = []
    for inv in d.invariants:
        if inv.on not in modeled or (inv.scope == "cross" and not joint):
            continue
        try:
            body = Expr(d, inv.on, "N", {}, joint)(inv.check)
        except Unsupported as e:
            _left(out.left_out, f"invariant {inv.id}", e)
            continue
        op = ident("Inv", inv.id)
        holds = f"(LET o == obj[i] IN Pass({body}))"
        if inv.scope == "aggregate":
            lines.append(f"{op} == \\A i \\in Ids_{ident(inv.on)} \\cap DOMAIN obj : {holds}")
        else:       # checked in settled states, beyond `within` (ADR-0060 §1)
            lines.append(f"Holds_{ident(inv.id)}(i) == ~(i \\in DOMAIN obj) \\/ {holds}")
            tolerated = (f" \\/ lag[{tla_str(inv.id + ':')} \\o i] < {inv.within}" if (inv.within or 0) > 0 else "")
            lines.append(f"{op} == Settled => \\A i \\in Ids_{ident(inv.on)} \\cap DOMAIN obj : "
                         f"Holds_{ident(inv.id)}(i){tolerated}")
            lag_defs += [(f"{a}:{b}", f"Holds_{ident(inv.id)}({tla_str(b)})") for a, b in lag_keys if a == inv.id]
        invs.append(op)
    if lag_keys:
        lines.append("NextLag == " + " @@ ".join(
            f"({tla_str(k)} :> IF ~Settled THEN lag[{tla_str(k)}] ELSE IF {h} THEN 0 ELSE lag[{tla_str(k)}] + 1)"
            for k, h in lag_defs))

    for name_, a in d.actions.items():
        obj = a.object_type
        tr = d.transitions.get(obj)
        if a.creates is not None:
            if a.creates not in d.objects:
                out.left_out[name_] = f"it creates an unknown {a.creates}"
                continue
            try:
                steps = _create(d, name_, a, actors, ids, fresh[a.creates], whole or d, joint,
                                keep + (["UNCHANGED appr"] if counted else []))
            except Unsupported as e:
                _left(out.left_out, name_, e)
                continue
            if not steps:
                out.left_out[name_] = "no actor of the model may take it"
                continue
            lines += [s for _, s in steps]
            out.steps += [op for op, _ in steps if op]
            out.origin.update({op: name_ for op, _ in steps if op})
            continue
        if tr is None and not joint:
            out.left_out[name_] = f"{obj} has no matrix"
            continue
        if obj not in instances and obj not in fresh:
            out.left_out[name_] = f"no fixture of {obj}, and nothing creates one"
            continue
        try:
            steps = _action(d, name_, a, tr, actors, ids, whole or d, joint, keep, counted)
        except Unsupported as e:
            _left(out.left_out, name_, e)
            continue
        if not steps:
            out.left_out[name_] = "no actor of the model may take it, or no cell allows it"
            continue
        lines += [s for _, s in steps]
        out.steps += [op for op, _ in steps if op]
        out.origin.update({op: f"{name_}, waiting for approvals" if op.startswith("Wait_") else name_ for op, _ in steps if op})

    if sysmoves:
        for kind, items in (("reaction", reactions), ("timer", timers)):
            for xid, x in sorted(items.items()):
                try:
                    steps = _system_move(d, kind, xid, x, lines, keep)
                except Unsupported as e:
                    _left(out.left_out, f"{kind} {xid}", e)
                    continue
                lines += [s for _, s in steps]
                out.steps += [o for o, _ in steps]
                out.origin.update({o: f"{kind} {xid}" for o, _ in steps})
    from ..semantics.fanout import stopped_in_world
    stopped = stopped_in_world(d)
    for op_name, op in sorted(d.operations.items()):
        if op_name in stopped:             # modeled, and refused there: what it does once the object is there is not checked
            out.left_out[f"operation {op_name}"] = stopped[op_name]
        try:
            steps = _operation(d, op_name, op, actors, ids, lines, post)
        except Unsupported as e:
            _left(out.left_out, f"operation {op_name}", e)
            continue
        lines += [s for _, s in steps]
        out.steps += [o for o, _ in steps]
        for o, _ in steps:
            k = o.rsplit("_", 1)[-1]
            out.origin[o] = (f"operation {op_name}, its start" if o.startswith("Start_") else
                             f"operation {op_name}, a resumed run" if o.startswith("Resume_") else
                             f"operation {op_name}, step {k}")

    # No move modeled: the next state is the same one (TLC refuses a constant `Next`); the initial
    # states are still checked, and `tlc.partial` says what the left-out moves could change.
    nxt = " \\/ ".join(out.steps) if out.steps else "UNCHANGED vars"
    lines += [f"Next == {nxt}", "Spec == Init /\\ [][Next]_vars",
              f"Bound == TLCGet(\"distinct\") < {bound}", "===="]
    out.module = "\n".join(lines) + "\n"
    out.cfg = "\n".join(["INIT Init", "NEXT Next", "CONSTRAINT Bound", "VIEW View", "CHECK_DEADLOCK FALSE",
                         *[f"INVARIANT {i}" for i in invs]]) + "\n"
    return out


def _action(d: Domain, name: str, a: Any, tr: Any, actors: dict[str, Any], ids: list[str], whole: Domain, joint: bool = False,
            keep: list[str] | None = None, counted: bool = False) -> list[tuple[str | None, str]]:
    """One step operator per actor that some rule of the action may admit. Each also has
    `Can_<action>_<role>(i, params)` (the gate admits it) and `Do_<action>_<role>(i, params)` (it
    happens), which an operation's step uses (ADR-0060 §3); those are definitions, not steps
    (`None`). In the joint model `system` takes no step on its own: it acts as a worker."""
    obj = a.object_type
    required = dict(a.params)
    pvars = {p: f"p_{ident(p)}" for p in required}
    # Only copied into fields nothing reads: one value stands for all.
    cands = tried(d, a, ids, joint)
    out = []
    for role, actor in sorted(actors.items()):
        if a.requires == "human" and actor.kind != "person":
            continue
        rules = [r for r in a.actor if (r.role if isinstance(r, ActorRule) else r) in actor.roles]
        if not rules:
            continue
        ex = Expr(d, obj, f"Actor_{ident(role)}", {p: v for p, v in pvars.items()}, joint)
        if any(isinstance(r, str) or not r.where for r in rules):
            who = "TRUE"
        else:
            who = " \\/ ".join(f"Pass({ex(r.where)})" for r in rules)
        moves = []
        from ..decl.rules import meets
        if tr is None:              # no matrix (joint model only): the action leaves the state as it is
            if covering(whole, name, None):
                raise Unsupported("an outcome rule on an object with no matrix", gap="outcome-rule-no-matrix")
            moves.append('<<"-", "-">>')
        for state, cells in (tr.matrix.items() if tr is not None else ()):
            to = _resolve(cells.get(name, "undecided"), actor.roles)
            if to is not None and all(meets(r, actor.kind, actor.roles) for _, r in covering(whole, name, state)):
                moves.append(f"<<{tla_str(state)}, {tla_str(to)}>>")   # an outcome rule removes the move (ADR-0048)
        if not moves:
            continue
        pre = [f"Pass({ex(p.check)})" for p in a.preconditions]
        for rid, rule in sorted(d.rules.items()):       # a `check` rule guards the moves it covers
            if isinstance(rule.requires, RuleCheck) and tr is not None:
                held = sorted(st for st in tr.matrix if any(r == rid for r, _ in covering(whole, name, st)))
                if held:
                    pre.append(f"(mv[1] \\notin {{{', '.join(tla_str(st) for st in held)}}} \\/ "
                               f"Pass({ex(rule.requires.check)}))")
        claims, late = [], []           # `late`: what the gate asks after the approvals
        if joint:                                       # reservations guard the move (ADR-0062 §2)
            for rid, r in sorted(d.reservations.items()):
                q = ident(rid)
                if r.on == obj and r.capacity is not None and tr is not None:
                    claims.append((q, r.while_in, r.capacity))
                if name in r.blocks:
                    late.append(f"Holders_{q}(Get(o, \"id\")) = {{}}")
        sets = {}
        for e in a.effects:
            for key, v in (e.set or {}).items():
                if key.startswith("new."):
                    raise Unsupported("new.", gap="new-path")
                attr = key.split(".", 1)[1] if key.startswith("target.") else key
                sets[attr] = f"Store({ex(v)})" if isinstance(v, str) else value(v)
        op = ident("Step", name, role)
        args = ", ".join(f"{pvars[p]} \\in {{{', '.join(value(v) for v in cands[p])}}}" for p in required)
        pre += _made_first(d, required, pvars, cands)
        params_rec = "<<" + ", ".join(f"<<{tla_str(p)}, {pvars[p]}>>" for p in required) + ">>"
        sf = tla_str(tr.field) if tr is not None else None
        for q, while_in, cap in claims:            # a new claim, or one on another key: read off the object as the step leaves it
            after = f"[obj EXCEPT ![i] = {_set_fields(sf, sets)}][i]"
            held = f"{{{', '.join(f'S({tla_str(x)})' for x in while_in)}}}"
            late.append(f"(LET n == {after} IN Get(n, {sf}) \\notin {held} \\/ (Get(o, {sf}) \\in {held} /\\ Key_{q}(o) = Key_{q}(n))"
                       f" \\/ Cardinality(Holders_{q}(Key_{q}(n)) \\ {{i}}) < {cap})")
        guard = ([f"Get(o, {sf}) = S(mv[1])"] if sf else []) + [who, *pre, *[f"Tag({v}) # \"e\"" for v in sets.values()]]
        change = f"obj' = [obj EXCEPT ![i] = {_set_fields(sf, sets)}]" + (" /\\ Reset(i)" if counted else "")
        if a.approvals is not None:
            if role != "system" or not joint:
                for o, waits in ((op, False), (ident("Wait", name, role), True)):
                    out.append((o, _approved_step(name, a.approvals, role, actor, o, waits, ident(obj), args, moves, guard, late,
                                                  change, [pvars[p] for p in required], params_rec, keep or [])))
            continue
        guard += late
        sig = "(" + ", ".join(["i", *(pvars[p] for p in required)]) + ")"
        gate = (f"i \\in Ids_{ident(obj)} \\cap DOMAIN obj /\\ \\E mv \\in {{{', '.join(moves)}}} :\n    LET o == obj[i] IN\n    /\\ " +
                "\n    /\\ ".join(guard))
        out.append((None, f"{ident('Can', name, role)}{sig} == {gate}"))
        out.append((None, f"{ident('Do', name, role)}{sig} == {gate}" +
                    f"\n    /\\ {change}"))
        if joint and role == "system":
            continue
        body = (f"{op} == \\E i \\in Ids_{ident(obj)} \\cap DOMAIN obj :" +
                (f" \\E {args} :" if args else "") +
                f"\n    /\\ {ident('Do', name, role)}{sig}" +
                f"\n    /\\ last' = <<{tla_str(name)}, {tla_str(role)}, i, {params_rec}>>" +
                "".join(f"\n    /\\ {k}" for k in (keep or [])))
        out.append((op, body))
    return out


def _approved_step(name: str, spec: Any, role: str, actor: Any, op: str, waits: bool, obj: str, args: str, moves: list[str],
                   guard: list[str], late: list[str], change: str, given: list[str], params_rec: str, keep: list[str]) -> str:
    """A step that waits for approvals, as `Interpreter._approve` counts them: the caller's approval counts for
    `from_role` while people of it are missing, and for the first role of `from_each` they hold that has none. Who
    approved already, or would count for nothing, is refused. The one that completes them takes the step, if no
    reservation refuses it. Any other is only recorded (`waits`), and `last` ends with "pending": an operator of its
    own, so that TLC's coverage tells an action that is taken from one that only ever waits."""
    def has(who: str, r: str) -> str:
        return f"(\\E x \\in {who} : {tla_str(r)} \\in x[5])"

    def people(who: str) -> str:
        return f"Cardinality({{x \\in {who} : {tla_str(spec.from_role)} \\in x[5]}})"
    mine = [f"(IF {people('live')} < {spec.count} THEN {{{tla_str(spec.from_role)}}} ELSE {{}})"] if spec.from_role in actor.roles else []
    each = "{}"
    for r in reversed([r for r in spec.from_each or [] if r in actor.roles]):
        each = f"(IF ~{has('live', r)} THEN {{{tla_str(r)}}} ELSE {each})"
    done = ([f"{people('all')} >= {spec.count}"] if spec.count is not None else []) + [has("all", r) for r in spec.from_each or []]
    last = f"last' = <<{tla_str(name)}, {tla_str(role)}, i, {params_rec}"
    # Completing one call empties all, so the others' approvals were for nothing: only one call waits at a time. Not
    # where the number of moves counts (a cross invariant's `within`).
    one = [] if any(k.startswith("lag'") for k in keep) else [f"\\A x \\in appr : x[1] # i \\/ (x[2] = {tla_str(name)} /\\ x[3] = ps)"]
    return (f"{op} == \\E i \\in Ids_{obj} \\cap DOMAIN obj :" + (f" \\E {args} :" if args else "") +
            f" \\E mv \\in {{{', '.join(moves)}}} :\n    LET o == obj[i]\n        ps == <<{', '.join(given)}>>"
            f"\n        live == {{x \\in appr : x[1] = i /\\ x[2] = {tla_str(name)} /\\ x[3] = ps}}"
            f"\n        mine == {' \\cup '.join([*mine, each])}"
            f"\n        all == live \\cup {{<<i, {tla_str(name)}, ps, {tla_str(actor.id)}, mine>>}} IN\n    /\\ " +
            "\n    /\\ ".join([*guard, f"\\A x \\in live : x[4] # {tla_str(actor.id)}", "mine # {}", *one]) +
            (f"\n    /\\ ~({' /\\ '.join(done)})\n    /\\ UNCHANGED obj /\\ appr' = appr \\cup all /\\ {last}, \"pending\">>" if waits else
             "".join(f"\n    /\\ {x}" for x in [*done, *late, change]) + f"\n    /\\ {last}>>") +
            "".join(f"\n    /\\ {k}" for k in keep))


def _create(d: Domain, name: str, a: Any, actors: dict[str, Any], ids: list[str], new_id: str, whole: Domain,
            joint: bool = False,
            keep: list[str] | None = None) -> list[tuple[str, str]]:
    """One step operator per actor that may take a creating action: from the empty world only,
    it makes `new_id` with every field of its type (null unless given), the declared params that
    name a field, the initial state, then each `set` effect (`new.` and `target.` alike)."""
    obj = a.creates
    tr = d.transitions.get(obj)
    names = set(d.objects[obj].properties) | {n for n, l in d.links.items() if l.from_ == obj}
    if tr is not None:
        names.add(tr.field)
    required = dict(a.params)
    pvars = {p: f"p_{ident(p)}" for p in required}
    cands = tried(d, a, ids, joint)
    base = {k: "N" for k in sorted(names)}
    base["id"] = value(new_id)
    for p in required:
        if p in names and (tr is None or p != tr.field):
            base[p] = pvars[p]
    if tr is not None and tr.initial:
        base[tr.field] = value(tr.initial)
    out = []
    from ..decl.rules import meets
    for role, actor in sorted(actors.items()):
        if a.requires == "human" and actor.kind != "person":
            continue
        if not all(meets(r, actor.kind, actor.roles) for _, r in covering(whole, name, None)):
            continue
        rules = [r for r in a.actor if (r.role if isinstance(r, ActorRule) else r) in actor.roles]
        if not rules:
            continue
        if joint and role == "system":
            continue
        ex = Expr(d, obj, f"Actor_{ident(role)}", dict(pvars), joint)
        who = "TRUE" if any(isinstance(r, str) or not r.where for r in rules) else \
            " \\/ ".join(f"Pass({ex(r.where)})" for r in rules)
        pre = [f"Pass({ex(p.check)})" for p in a.preconditions]
        pre += [f"Pass({ex(r.requires.check)})" for _, r in covering(whole, name, None) if isinstance(r.requires, RuleCheck)]
        sets = {}
        for e in a.effects:
            for key, v in (e.set or {}).items():
                attr = key.split(".", 1)[1] if key.startswith(("target.", "new.")) else key
                sets[attr] = f"Store({ex(v)})" if isinstance(v, str) else value(v)
        new = record(base)
        for attr, v in sorted(sets.items()):
            new = f"(({tla_str(attr)} :> {v}) @@ {new})"         # in brackets: `:>` binds tighter than `@@`
        op = ident("Create", name, role)
        args = ", ".join(f"{pvars[p]} \\in {{{', '.join(value(v) for v in cands[p])}}}" for p in required)
        params_rec = "<<" + ", ".join(f"<<{tla_str(p)}, {pvars[p]}>>" for p in required) + ">>"
        empty = f"{tla_str(new_id)} \\notin DOMAIN obj" if joint else "DOMAIN obj = {}"
        for rid, r in sorted(d.reservations.items()) if joint else ():       # the new object's claim (ADR-0062 §2)
            if r.on == obj and r.capacity is not None and tr is not None:         # by the stage its effects leave it in
                held = f"{{{', '.join(f'S({tla_str(x)})' for x in r.while_in)}}}"
                pre.append(f"(LET n == {new} IN Get(n, {tla_str(tr.field)}) \\notin {held} \\/ "
                           f"Cardinality(Holders_{ident(rid)}(Key_{ident(rid)}(n))) < {r.capacity})")
        pre += _made_first(d, required, pvars, cands)
        guard = [empty, who, *pre, *[f"Tag({v}) # \"e\"" for v in sets.values()]]
        body = (f"{op} ==" + (f" \\E {args} :" if args else "") +
                "\n    LET o == [x \\in {} |-> N] IN\n    /\\ " + "\n    /\\ ".join(guard) +
                f"\n    /\\ obj' = ({tla_str(new_id)} :> {new})" + (" @@ obj" if joint else "") +
                f"\n    /\\ last' = <<{tla_str(name)}, {tla_str(role)}, {tla_str(new_id)}, {params_rec}>>" +
                "".join(f"\n    /\\ {k}" for k in (keep or [])))
        out.append((op, body))
    return out


def _operation(d: Domain, name: str, op: Any, actors: dict[str, Any], ids: list[str], defined: list[str],
               post: list[str]) -> list[tuple[str, str]]:
    """The moves of an operation's one run (ADR-0060 §3), as the explorer takes them: start it, by
    its first role, with each candidate of its params; take its next step, written, stopped after
    (not the last step), refused (the gate does not admit it), or failed (nothing written; tried
    again while `retries` allows); and resume a stopped run. `last` names each move:
    `<<"op", name, "start", role, params>>`, `<<"op", name, "step", k, outcome, action, target>>`,
    `<<"op", name, "resume">>`."""
    role = op.actor[0]
    if role not in actors:
        raise Unsupported(f"the role {role}, which no actor of the model has")
    if "system" not in actors:
        raise Unsupported("steps with no `system` actor in the model")
    lagged = list(post)            # the lag count, and the reactions and timers a step moves
    out = []
    required = dict(op.params)
    pvars = {p: f"p_{ident(p)}" for p in required}
    cands = tried_in_operation(d, op, ids)
    q = tla_str(name)
    args = ", ".join(f"{pvars[p]} \\in {{{', '.join(value(v) for v in cands[p])}}}" for p in sorted(required))
    params_fn = " @@ ".join(f"({tla_str(p)} :> {pvars[p]})" for p in sorted(required)) or "[x \\in {} |-> N]"
    params_rec = "<<" + ", ".join(f"<<{tla_str(p)}, {pvars[p]}>>" for p in sorted(required)) + ">>"
    start = ident("Start", name)
    out.append((start, f"{start} ==" + (f" \\E {args} :" if args else "") +
                f"\n    /\\ runs[{q}].status = \"idle\"" +
                "".join(f"\n    /\\ {g}" for g in _made_first(d, required, pvars, cands)) +
                f"\n    /\\ runs' = [runs EXCEPT ![{q}] = [status |-> \"running\", step |-> 0, tries |-> 0, items |-> {{}}, "
                f"params |-> {params_fn}]]" +
                f"\n    /\\ Same\n    /\\ last' = <<\"op\", {q}, \"start\", {tla_str(role)}, {params_rec}>>" +
                "".join(f"\n    /\\ {k}" for k in lagged)))
    ex_params = {p: f"runs[{q}].params[{tla_str(p)}]" for p in required}
    for k, step in enumerate(op.steps):
        a = d.actions[step.do]
        if not any(o.startswith(ident("Do", step.do, "system") + "(") for o in defined):
            raise Unsupported(f"the step {step.do}, which the model leaves out")
        if step.for_each is not None:                   # ADR-0066 §3: one move per item
            out.append(_fan_out_step(d, name, op, k, step, a, ex_params, defined, lagged))
            continue
        ex = Expr(d, a.object_type, "Actor_system", ex_params, True)
        tid = ex(step.target)
        call, given = _step_params(a, step, ex)
        is_last = k + 1 == len(op.steps)
        nxt = '"done"' if is_last else '"running"'
        tgt = 'IF Tag(t) = "s" THEN t[2] ELSE "?"'
        def moved(outcome: str) -> str:
            return f"last' = <<\"op\", {q}, \"step\", {k + 1}, \"{outcome}\", {tla_str(step.do)}, {tgt}>>"
        branches = [
            f"/\\ Tag(t) = \"s\"{given} /\\ {ident('Do', step.do, 'system')}{call}\n"
            f"          /\\ runs' = [runs EXCEPT ![{q}].step = {k + 1}, ![{q}].tries = 0, ![{q}].status = {nxt}]\n"
            f"          /\\ {moved('written')}"]
        if not is_last:
            branches.append(
                f"/\\ Tag(t) = \"s\"{given} /\\ {ident('Do', step.do, 'system')}{call}\n"
                f"          /\\ runs' = [runs EXCEPT ![{q}].step = {k + 1}, ![{q}].tries = 0, ![{q}].status = \"stopped\"]\n"
                f"          /\\ {moved('stopped')}")
        branches.append(
            f"/\\ ~(Tag(t) = \"s\"{given} /\\ {ident('Can', step.do, 'system')}{call})\n"
            f"          /\\ runs' = [runs EXCEPT ![{q}].status = \"refused\"] /\\ Same\n"
            f"          /\\ {moved('refused')}")
        branches.append(
            f"/\\ runs' = [runs EXCEPT ![{q}].tries = @ + 1, ![{q}].status = "
            f"IF runs[{q}].tries + 1 > {op.retries} THEN \"failed\" ELSE \"running\"] /\\ Same\n"
            f"          /\\ {moved('failed')}")
        opn = ident("OpStep", name, str(k + 1))
        out.append((opn, f"{opn} ==\n    /\\ runs[{q}].status = \"running\" /\\ runs[{q}].step = {k}\n"
                    f"    /\\ LET t == {tid} IN\n       \\/ " + "\n       \\/ ".join(branches) +
                    "".join(f"\n    /\\ {x}" for x in lagged)))
    if op.resume:
        res = ident("Resume", name)
        out.append((res, f"{res} ==\n    /\\ runs[{q}].status = \"stopped\"\n"
                    f"    /\\ runs' = [runs EXCEPT ![{q}].status = \"running\"] /\\ Same\n"
                    f"    /\\ last' = <<\"op\", {q}, \"resume\">>" + "".join(f"\n    /\\ {x}" for x in lagged)))
    return out


def _step_params(a: Any, step: Any, ex: Expr) -> tuple[str, str]:
    """An operation's step as a call: the target and each param of its action, null for one the step leaves out,
    and the gate's own check on them (`invalid_params`): each could be worked out, a required one is there, and
    one that is there is of its type."""
    def of_type(s: Any, v: str) -> str:
        tag = f"Tag({v}) = \"{ {'integer': 'i', 'number': 'i', 'boolean': 'b'}.get(s.type or '', 's')}\""
        return tag if s.enum is None else f"{v} \\in {{{', '.join(value(x) for x in s.enum)}}}"

    def fits(s: Any, v: str) -> str:
        one = of_type(s, f"{v}[2][k]") if s.many else of_type(s, v)
        one = f"(Tag({v}) = \"l\" /\\ \\A k \\in 1..Len({v}[2]) : {one})" if s.many else one
        return f"(Tag({v}) = \"n\" \\/ {one})" if s.optional else f"({one})"
    args = {p: ex(step.params[p]) if p in step.params else "N" for p in a.params}
    given = "".join(f" /\\ {fits(a.params[p], v)}" for p, v in args.items() if v != "N" or not a.params[p].optional)
    return "(t[2]" + "".join(f", {v}" for v in args.values()) + ")", given


def _fan_out_step(d: Domain, name: str, op: Any, k: int, step: Any, a: Any, ex_params: dict[str, str],
                  defined: list[str], lagged: list[str]) -> tuple[str, str]:
    """A step with `for_each` (ADR-0066 §3), as the explorer takes it: the set is read from the
    object `from` names, as it is now; the first item not yet written is taken (written, stopped
    after, refused or failed), and the run stays on the step while items are left; the last item
    moves it on. With none left (an empty set, or a run resumed after its last item), one move
    passes the step. A `from` that names no object refuses the run. The run keeps the items written
    (`items`), as the execution's keys do."""
    from ..semantics.fanout import listed_type
    m = re.fullmatch(r"params\.([A-Za-z_][A-Za-z0-9_]*)", (step.from_ or "").strip())
    spec = op.params.get(m.group(1)) if m else None
    if spec is None or spec.ref is None or spec.many:
        raise Unsupported("a `from` that is not a param naming one object", gap="fan-out-from")
    q = tla_str(name)
    fid = Expr(d, a.object_type, "Actor_system", ex_params, True)(step.from_)
    items = Expr(d, spec.ref, "Actor_system", ex_params, True)(step.for_each)
    of = listed_type(d, op, step)            # a list that names an object not there refuses the step (ADR-0078)
    if items.startswith("LinkMany("):
        items = f"LinkWhole({items[len('LinkMany('):]}"
    elif of is not None:
        items = f"IdsWhole({f'Ids_{ident(of)}' if _ids(d, of) else '{}'} \\cap DOMAIN obj, IdsOnly({items}))"
    else:
        items = f"IdsOnly({items})"
    tid = Expr(d, a.object_type, "Actor_system", ex_params, True, {"item": "S(it)"})(step.target)
    call, given = _step_params(a, step, Expr(d, a.object_type, "Actor_system", ex_params, True, {"item": "S(it)"}))
    last_step = k + 1 == len(op.steps)
    after = '"done"' if last_step else '"running"'

    def moved(outcome: str, target: str) -> str:
        return f"last' = <<\"op\", {q}, \"step\", {k + 1}, \"{outcome}\", {tla_str(step.do)}, {target}>>"

    on = (f"[runs EXCEPT ![{q}].step = IF more THEN {k} ELSE {k + 1}, ![{q}].tries = 0, "
          f"![{q}].items = IF more THEN @ \\cup {{it}} ELSE {{}}")
    tgt = 'IF Tag(t) = "s" THEN t[2] ELSE "?"'
    branches = [
        (f"/\\ Tag(t) = \"s\"{given} /\\ {ident('Do', step.do, 'system')}{call}\n"
         f"                      /\\ runs' = {on}, ![{q}].status = IF more THEN \"running\" ELSE {after}]\n"
         f"                      /\\ {moved('written', tgt)}"),
        (f"/\\ Tag(t) = \"s\"{given} /\\ {ident('Do', step.do, 'system')}{call}"
         + (" /\\ more" if last_step else "") + "\n"
         f"                      /\\ runs' = {on}, ![{q}].status = \"stopped\"]\n"
         f"                      /\\ {moved('stopped', tgt)}"),
        (f"/\\ ~(Tag(t) = \"s\"{given} /\\ {ident('Can', step.do, 'system')}{call})\n"
         f"                      /\\ runs' = [runs EXCEPT ![{q}].status = \"refused\"] /\\ Same\n"
         f"                      /\\ {moved('refused', tgt)}"),
        (f"/\\ runs' = [runs EXCEPT ![{q}].tries = @ + 1, ![{q}].status = "
         f"IF runs[{q}].tries + 1 > {op.retries} THEN \"failed\" ELSE \"running\"] /\\ Same\n"
         f"                      /\\ {moved('failed', tgt)}")]
    opn = ident("OpStep", name, str(k + 1))
    body = (f"{opn} ==\n    /\\ runs[{q}].status = \"running\" /\\ runs[{q}].step = {k}\n"
            f"    /\\ LET f == {fid}\n"
            f"           xs == IF Tag(f) = \"s\" /\\ f[2] \\in DOMAIN obj THEN (LET o == obj[f[2]] IN {items}) ELSE E\n"
            f"           todo == IF Tag(xs) = \"l\" THEN SelectSeq(Ids(xs), LAMBDA x : x \\notin runs[{q}].items) ELSE <<>>\n"
            f"       IN \\/ /\\ Tag(xs) # \"l\"\n"
            f"             /\\ runs' = [runs EXCEPT ![{q}].status = \"refused\"] /\\ Same\n"
            f"             /\\ {moved('refused', '"?"')}\n"
            f"          \\/ /\\ Tag(xs) = \"l\" /\\ Len(todo) = 0\n"
            f"             /\\ runs' = [runs EXCEPT ![{q}].step = {k + 1}, ![{q}].tries = 0, ![{q}].items = {{}}, "
            f"![{q}].status = {after}]\n"
            f"             /\\ Same /\\ {moved('written', '"-"')}\n"
            f"          \\/ /\\ Tag(xs) = \"l\" /\\ Len(todo) > 0\n"
            f"             /\\ LET it == todo[1]\n"
            f"                   more == Len(todo) > 1\n"
            f"                   t == {tid}\n"
            f"               IN \\/ " + "\n                  \\/ ".join(branches) +
            "".join(f"\n    /\\ {x}" for x in lagged))
    if not any(o.startswith(ident("Do", step.do, "system") + "(") for o in defined):
        raise Unsupported(f"the step {step.do}, which the model leaves out")
    return opn, body


def _queued(d: Domain, modeled: list[str], lines: list[str], left_out: dict[str, str]) -> tuple[dict, dict]:
    """The definitions a step needs to queue reactions and re-arm timers (ADR-0061 §2):
    `Trig(F0, F1)`, the reactions a change from F0 to F1 queues (its `when` false for the object
    before and true after, read against F1, as the explorer reads it), and `Rearm(F, Fs)`, the fired
    timers whose object is still in their state. A reaction or timer the model cannot hold is left
    out and named; the rest are returned."""
    lines.append("Empty == [x \\in {} |-> N]")
    reactions, timers, trig = {}, {}, []
    for rid, r in sorted(d.reactions.items()):
        try:
            if r.on not in modeled:
                raise Unsupported(f"its object {r.on}, with none in the model")
            q = ident(rid)
            body = Expr(d, r.on, "N", {}, True, objvar="F", old="p")(r.when)
            reach = _reach(d, r)
        except Unsupported as e:
            _left(left_out, f"reaction {rid}", e)
            continue
        lines.append(f"When_{q}(F, o, p) == Pass({body})")
        lines.append(f"Reach_{q}(F, o) == {reach}")
        lines.append(
            f"Trig_{q}(F0, F1) == {{<<{tla_str(rid)}, x>> : x \\in UNION {{Reach_{q}(F1, F1[j]) : "
            f"j \\in {{j \\in Ids_{ident(r.on)} \\cap DOMAIN F1 : (j \\notin DOMAIN F0 \\/ F0[j] # F1[j]) "
            f"/\\ When_{q}(F1, F1[j], IF j \\in DOMAIN F0 THEN F0[j] ELSE Empty) "
            f"/\\ ~(j \\in DOMAIN F0 /\\ When_{q}(F1, F0[j], F0[j]))}}}}}}")
        trig.append(f"Trig_{q}(F0, F1)")
        reactions[rid] = r
    lines.append("Trig(F0, F1) == " + (" \\cup ".join(trig) if trig else "{}"))
    armed = []
    for tid, t in sorted(d.timers.items()):
        tr = d.transitions.get(t.on)
        if t.on not in modeled or tr is None:
            left_out[f"timer {tid}"] = f"it uses its object {t.on}, with none in the model"
            continue
        armed.append(f"t = {tla_str(tid)} -> Get(r, {tla_str(tr.field)}) = S({tla_str(t.in_state)})")
        timers[tid] = t
    lines.append("Armed(t, r) == " + (("CASE " + " [] ".join(armed) + " [] OTHER -> FALSE") if armed else "FALSE"))
    lines.append("Rearm(F, Fs) == {f \\in Fs : f[2] \\in DOMAIN F /\\ Armed(f[1], F[f[2]])}")
    return reactions, timers


def _reach(d: Domain, r: Any) -> str:
    """The ids a reaction's `to` names, from the changed object `o`, as a TLA+ set."""
    m = re.fullmatch(r"""referrers\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)""", r.to.strip())
    if m:
        link = d.links.get(m.group(1))
        if link is None or not (any(link.from_ in fx for fx in d.world.fixtures) or
                                any(a.creates == link.from_ for a in d.actions.values())):
            raise Unsupported(f"its `to`, {r.to}, with no {link.from_ if link else '?'} in the model")
        return (f"{{x \\in Ids_{ident(link.from_)} \\cap DOMAIN F : "
                f"Names(F[x], {tla_str(m.group(1))}, Get(o, \"id\"))}}")
    link = r.to.strip()
    return (f"LET v == Get(o, {tla_str(link)}) IN IF Tag(v) = \"s\" THEN {{v[2]}} "
            f"ELSE IF Tag(v) = \"l\" THEN {{v[2][k][2] : k \\in {{k \\in 1..Len(v[2]) : Tag(v[2][k]) = \"s\"}}}} "
            f"ELSE {{}}")


def _system_move(d: Domain, kind: str, xid: str, x: Any, defined: list[str], keep: list[str]) -> list[tuple[str, str]]:
    """`Deliver_<reaction>`: take a queued reaction's action on its object, as `system`, through
    the gate, and drop it from `pending`; refused, it changes nothing else. `Fire_<timer>`: fire a
    timer on an object in its state that has not fired for this entry (ADR-0061 §2)."""
    do, can = ident("Do", x.do, "system"), ident("Can", x.do, "system")
    if not any(line.startswith(do + "(") for line in defined):
        raise Unsupported(f"its action {x.do}, which the model leaves out for `system`")
    a = d.actions[x.do]
    if any(not p.optional for p in a.params.values()):
        raise Unsupported(f"its action {x.do}, which takes params", gap="system-move-params")
    with_ = "(i" + ", N" * len(a.params) + ")"               # it gives none of the action's params, all optional
    rest = [k for k in keep if not k.startswith(("pending'", "fired'"))]
    tail = "".join(f"\n    /\\ {k}" for k in rest)
    q = tla_str(xid)
    if kind == "reaction":
        op = ident("Deliver", xid)
        body = (f"{op} == \\E q \\in pending : q[1] = {q} /\\ LET i == q[2] IN\n"
                f"    /\\ \\/ /\\ {do}{with_} /\\ pending' = (pending \\ {{q}}) \\cup Trig(obj, obj') "
                f"/\\ fired' = Rearm(obj', fired)\n          /\\ last' = <<\"reaction\", {q}, i, \"delivered\">>\n"
                f"       \\/ /\\ ~{can}{with_} /\\ pending' = pending \\ {{q}} /\\ Same /\\ UNCHANGED fired\n"
                f"          /\\ last' = <<\"reaction\", {q}, i, \"refused\">>" + tail)
    else:
        op = ident("Fire", xid)
        body = (f"{op} == \\E i \\in Ids_{ident(x.on)} \\cap DOMAIN obj : Armed({q}, obj[i]) /\\ <<{q}, i>> \\notin fired /\\\n"
                f"    /\\ \\/ /\\ {do}{with_} /\\ pending' = pending \\cup Trig(obj, obj') "
                f"/\\ fired' = Rearm(obj', fired \\cup {{<<{q}, i>>}})\n          /\\ last' = <<\"timer\", {q}, i, \"fired\">>\n"
                f"       \\/ /\\ ~{can}{with_} /\\ fired' = fired \\cup {{<<{q}, i>>}} /\\ Same /\\ UNCHANGED pending\n"
                f"          /\\ last' = <<\"timer\", {q}, i, \"refused\">>" + tail)
    return [(op, body)]


def _unread_params(d: Domain, action: Any) -> set[str]:
    """The params of an action on an existing object that only an effect copies into a field
    (`target.f: params.p`), where no other expression of the action reads `params.p` and no
    expression of the domain reads a field `f` (a precondition, an actor rule, an effect, a call's
    inputs, an invariant, a rule or a handoff). Their values cannot change any step or check, so
    TLC tries one (as `_reads` does for creation); otherwise each stored string multiplies the
    states."""
    copies: dict[str, set[str]] = {}
    own: list[str] = [p.check for p in action.preconditions]
    own += [r.where for r in action.actor if isinstance(r, ActorRule) and r.where]
    for e in action.effects:
        own += [v for v in (e.with_ or {}).values() if isinstance(v, str)]
        for key, v in (e.set or {}).items():
            m = re.fullmatch(r"params\.([A-Za-z_][A-Za-z0-9_]*)", v.strip()) if isinstance(v, str) else None
            if m and key.startswith("target."):
                copies.setdefault(m.group(1), set()).add(key.split(".", 1)[1])
            elif isinstance(v, str):
                own.append(v)
    if not copies:
        return set()
    own += [r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck)]
    texts = own + _texts(d, but=action)
    blob = " ".join(texts)
    return {p for p, fields in copies.items()
            if not re.search(rf"\bparams\.{p}\b", " ".join(own))
            and not any(re.search(rf"\b{f}\b", blob) for f in fields)}      # by a path, or by `referrers('f')`


def _unused_params(d: Domain, action: Any) -> set[str]:
    """The params no expression of the action, and no `check` rule, mentions: where the effect that used one was cut
    (`cut.py`), its values make the same move many times."""
    said = " ".join(v for e in action.effects for v in (e.with_ or {}).values() if isinstance(v, str))
    return {p for p in set(action.params) - _asked(d, action) if not re.search(rf"\bparams\.{p}\b", said)}


def _asked(d: Domain, action: Any) -> set[str]:
    """The params some expression that decides or makes the action's move reads."""
    text = [p.check for p in action.preconditions]
    text += [r.where for r in action.actor if isinstance(r, ActorRule) and r.where]
    text += [v for e in action.effects for v in (e.set or {}).values() if isinstance(v, str)]
    text += [r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck)]
    return {p for p in action.params if re.search(rf"\bparams\.{p}\b", " ".join(text))}


def _texts(d: Domain, but: Any = None) -> list[str]:
    """Every expression of the domain, but those of the action `but`."""
    texts: list[str] = []
    for a in d.actions.values():
        if a is but:
            continue
        texts += [p.check for p in a.preconditions]
        texts += [r.where for r in a.actor if isinstance(r, ActorRule) and r.where]
        for e in a.effects:
            texts += [v for v in (e.set or {}).values() if isinstance(v, str)]
            texts += [v for v in (e.with_ or {}).values() if isinstance(v, str)]
    texts += [i.check for i in d.invariants]
    texts += [r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck)]
    texts += [r.key for r in d.reservations.values()]
    texts += [tr.field for tr in d.transitions.values()]         # the matrix, timers and reservations read the stage
    for x in d.reactions.values():
        texts += [x.when, x.to]
    for h in d.handoffs.values():
        texts += [h.target, *h.params.values()]
    for op in d.operations.values():
        for st in op.steps:
            texts += [st.target, *st.params.values(), st.for_each or "", st.from_ or ""]
    return texts


def _reads(d: Domain, obj: str, creating: Any, joint: bool = False) -> set[str]:
    """Field and param names an expression may read on objects of `obj`: in the creating
    action, in any action on `obj`, in the rules, and in `obj`'s invariants; in the joint model anywhere, since
    a rule on another object may read it too. A param no expression reads
    cannot change any step or check, so creation tries one value for it."""
    texts = [p.check for p in creating.preconditions]
    texts += [r.where for r in creating.actor if isinstance(r, ActorRule) and r.where]
    texts += [v for e in creating.effects for v in (e.set or {}).values() if isinstance(v, str)]
    for a in d.actions.values():
        if a.object_type != obj:
            continue
        texts += [p.check for p in a.preconditions]
        texts += [r.where for r in a.actor if isinstance(r, ActorRule) and r.where]
        texts += [v for e in a.effects for v in (e.set or {}).values() if isinstance(v, str)]
    texts += [i.check for i in d.invariants if i.on == obj]
    texts += _texts(d) if joint else [r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck)]
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", " ".join(texts)))
    return {p for p in creating.params if p in words}


def _time_tables(d: Domain) -> list[str]:
    """Time, frozen at the harness's clock (replay uses the same one). Every ISO time the model
    can hold (the fixtures' values, the datetime candidates, the clock's own) gets its offset in
    seconds from the clock (`Secs`), and, when it is a whole number of days, `days_since` of it
    (`Days`): the interpreter's `days_since` is fractional, so a time that is not whole days
    from the clock fails closed (`E`) and is named as such."""
    from datetime import datetime, timezone

    from ..harness.run import NOW
    now_iso = NOW.isoformat()

    def walk(v: Any):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
    found: dict[str, int] = {}
    for s_ in [now_iso, *DATES, *(x for fx in d.world.fixtures for data in fx.values() for x in walk(data))]:
        try:
            t = datetime.fromisoformat(s_)
        except ValueError:
            continue
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        found[s_] = int((t - NOW).total_seconds())
    secs = " @@ ".join(f"({tla_str(k)} :> {v})" for k, v in sorted(found.items())) or "[x \\in {} |-> 0]"
    whole = {k: -v // 86400 for k, v in found.items() if v % 86400 == 0}
    days = " @@ ".join(f"({tla_str(k)} :> {v})" for k, v in sorted(whole.items())) or "[x \\in {} |-> 0]"
    return [f"NowIso == {tla_str(now_iso)}", f"Secs == {secs}", f"Days == {days}"]


def _set_fields(sf: str | None, sets: dict[str, str]) -> str:
    """The new instance: the state field moved, then each `set` effect, on fields present or
    added (a function's domain grows with `@@`). With no matrix, only the effects."""
    new = f"({sf} :> S(mv[2])) @@ o" if sf else "o"
    for attr, v in sorted(sets.items()):
        new = f"({tla_str(attr)} :> {v}) @@ ({new})"
    return new


def _resolve(c: Any, roles: tuple[str, ...]) -> str | None:
    """The target state a cell allows an actor with these roles, or None."""
    if isinstance(c, Target):
        return c.to
    if isinstance(c, Deny) or c in ("n/a", "undecided"):
        return None
    if isinstance(c, ByRole):
        listed = [c.by_role[r] for r in roles if r in c.by_role]
        if not listed or any(isinstance(x, Deny) or x in ("n/a", "undecided") for x in listed):
            return None
        tos = {x.to if isinstance(x, Target) else x for x in listed}
        return tos.pop() if len(tos) == 1 else None
    return c


def write(e: Export, out_dir: Any) -> None:
    from pathlib import Path as P
    d = P(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{e.name}.tla").write_text(e.module)
    (d / f"{e.name}.cfg").write_text(e.cfg)
    (d / f"{e.name}.left-out.json").write_text(json.dumps(e.left_out, indent=2, sort_keys=True) + "\n")


__all__ = ["BOUND", "Export", "Unsupported", "export", "value", "write"]
