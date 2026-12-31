"""The part of a declaration one invariant depends on, for TLC to check alone.

A model of a whole declaration can have too many states: every field any action writes multiplies them, and a
field an effect increments has no bound. An invariant reads a few fields. What writes those, what guards those
writes, and what the guards read, and so on, is all that can change whether it holds. The rest is cut: actions,
operations, reactions, timers and reservations that touch none of it, and the effects on fields nothing kept
reads. A run of the whole model, without the moves that were cut, is a run of the part, and the other way
round, so the part breaks the invariant exactly where the whole does.

- Fields go by name: a name read anywhere in the part keeps every write to it, on any object type the part holds.
  It holds the invariant's type, those of its actions, and both ends of every link it names. That keeps too
  much, never too little.
- An effect whose value may fail to evaluate refuses its action, so it stays. Adding to a whole number is taken
  not to fail, though it does where the field is empty: the part then has a move the gate refuses. A break found
  through it is not reproduced (`model mismatch`), which does not pass.
- An invariant with `within` counts moves, whatever they do, so nothing is cut for it.
"""
from __future__ import annotations

from typing import Any

from ..decl.models import ActorRule, Domain, RuleCheck
from ..expr import parse
from ..expr.ast import Arith, Call, Literal, Path
from ..expr.text import nodes


def _words(*texts: Any) -> set[str]:
    """The names expressions read: each step of a path, but a param's or an actor's own name, which is no field of an
    object, and each string, which may name a link (`referrers('held-by')`)."""
    out: set[str] = set()
    for t in texts:
        for n in nodes(parse(t)) if isinstance(t, str) else ():
            if isinstance(n, Path):
                out.update(n.attrs[1:] if n.root in ("params", "actor") else (n.root, *n.attrs))
            elif isinstance(n, Literal) and isinstance(n.value, str):
                out.add(n.value)
    return out


def _cannot_fail(d: Domain, a: Any, v: Any) -> bool:
    if not isinstance(v, str):
        return True

    def whole(n: Any) -> bool:
        if isinstance(n, Literal):
            return isinstance(n.value, int) and not isinstance(n.value, bool)
        if isinstance(n, Arith):
            return n.op in ("+", "-", "*") and whole(n.left) and whole(n.right)
        if isinstance(n, Path) and len(n.attrs) == 1 and n.root in ("target", "params"):
            of = a.params if n.root == "params" else d.objects[a.object_type].properties
            spec = of.get(n.attrs[0])                  # an optional one may be empty, and then adding to it fails
            return spec is not None and spec.type == "integer" and not spec.optional
        return False
    n = parse(v)
    return isinstance(n, (Literal, Path)) or (isinstance(n, Call) and n.name == "now") or whole(n)


def _field(key: str) -> str:
    return key.split(".", 1)[1] if "." in key else key


def cut(d: Domain, inv: Any) -> Domain:
    """`d` with the invariant alone and only what it depends on."""
    if inv.within:
        return d.model_copy(update={"invariants": [inv]})
    stage = {obj: tr.field for obj, tr in d.transitions.items()}
    names, types = _words(inv.check), {inv.on}
    kept: set[str] = set()                                # actions
    ops: set[str] = set()

    def moves(name: str, a: Any) -> bool:
        """Does it write a field the part reads, or make an object of a type the part holds?"""
        if a.object_type not in types:
            return False
        if a.creates is not None:
            return True
        fields = {_field(k) for e in a.effects for k in e.set or {}}
        if a.object_type in stage and any(name in cells for cells in d.transitions[a.object_type].matrix.values()):
            fields.add(stage[a.object_type])
        return bool(fields & names)

    def grown() -> tuple[int, ...]:
        return len(names), len(types), len(kept), len(ops)
    before: tuple[int, ...] = ()
    while grown() != before:
        before = grown()
        for n, link in d.links.items():
            if n in names:
                types.update((link.from_, link.to))
        kept.update(n for n, a in d.actions.items() if moves(n, a))
        for n, op in d.operations.items():
            if any(s.do in kept for s in op.steps):       # a step that is refused stops the ones after it
                ops.add(n)
                kept.update(s.do for s in op.steps)
                names.update(_words(*(x for s in op.steps for x in (s.target, *s.params.values(), s.for_each, s.from_))))
                types.update(p.ref for p in op.params.values() if p.ref)
        for n in kept:
            a = d.actions[n]
            types.update({a.object_type} | {p.ref for p in a.params.values() if p.ref})
            names.update({stage[a.object_type]} if a.object_type in stage else ())
            names.update(_words(*(p.check for p in a.preconditions), *(r.where for r in a.actor if isinstance(r, ActorRule))))
            for e in a.effects:
                for k, v in (e.set or {}).items():
                    if _field(k) in names or not _cannot_fail(d, a, v):
                        names.update({_field(k)} | _words(v))
        if kept:
            names.update(_words(*(r.requires.check for r in d.rules.values() if isinstance(r.requires, RuleCheck))))
        for r in _met(d, kept).values():
            types.add(r.on)
            names.update(_words(r.key) | ({stage[r.on]} if r.on in stage else set()))
        for x in (*d.reactions.values(), *d.timers.values()):
            if x.do in kept:
                types.add(x.on)
                names.update(_words(getattr(x, "when", None), getattr(x, "to", None)) | ({stage[x.on]} if x.on in stage else set()))

    def lean(a: Any) -> Any:
        effects = []
        for e in a.effects:
            if e.set is None:                  # a service call: the model holds none
                continue
            left = {k: v for k, v in e.set.items() if _field(k) in names or a.creates is not None}
            if left:
                effects.append(e.model_copy(update={"set": left}))
        return a.model_copy(update={"effects": effects})
    return d.model_copy(update={
        "invariants": [inv], "actions": {n: lean(a) for n, a in d.actions.items() if n in kept},
        "operations": {n: op for n, op in d.operations.items() if n in ops},
        "reactions": {n: x for n, x in d.reactions.items() if x.do in kept},
        "timers": {n: x for n, x in d.timers.items() if x.do in kept},
        "reservations": _met(d, kept)})


def _met(d: Domain, kept: set[str]) -> dict[str, Any]:
    """The reservations a kept action claims, gives up or is blocked by."""
    on = {d.actions[n].object_type for n in kept}
    return {n: r for n, r in d.reservations.items() if r.on in on or set(r.blocks) & kept}


def cuts(d: Domain) -> list[Domain]:
    """One part per invariant, those that depend on the same things together. Empty where cutting takes nothing away."""
    def shape(x: Domain) -> tuple[Any, ...]:
        return (tuple((n, tuple(tuple(e.set.items()) for e in a.effects if e.set)) for n, a in x.actions.items()),
                tuple(x.operations), tuple(x.reactions), tuple(x.timers), tuple(x.reservations))
    out: dict[tuple[Any, ...], Domain] = {}
    for inv in d.invariants:
        part = cut(d, inv)
        same = out.get(shape(part))
        out[shape(part)] = part if same is None else same.model_copy(update={"invariants": [*same.invariants, inv]})
    return [] if list(out) == [shape(d)] else list(out.values())


__all__ = ["cut", "cuts"]
