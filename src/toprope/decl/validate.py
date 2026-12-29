"""Structural validation of a declaration (the first change check, ADR-0009).

Returns issues instead of raising, so a change report can list all of them at once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..errors import fixed
from ..expr import ParseError, Path, parse, paths_read
from ..expr.text import unparse
from .models import (
    RESERVED_ACTORS,
    ActorRule,
    ByRole,
    Deny,
    Domain,
    RuleCheck,
    RuleRoles,
    Target,
    UNASSIGNED,
)

RESERVED_CELLS = {"n/a", "undecided"}
ROOTS = {"target", "actor", "params", "new"}


# Every action surface (MCP tools, generated UI) carries these besides the declared params.
RESERVED_PARAMS = frozenset({"target_id", "new_id", "idempotency_key", "thread_id", "run_id"})
# Params are read in expressions as `params.<name>`, so a name is an expression identifier.
PARAM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Issue:
    code: str      # e.g. unknown-object, unknown-state, parse-error
    where: str     # dotted location in the declaration
    message: str
    severity: str = "error"  # error | warning

    def __post_init__(self) -> None:
        """The message names its fix (`fixes.py`), once, even when an issue is passed on."""
        from ..errors import MARK
        from .fixes import ISSUE_FIXES
        fix = ISSUE_FIXES.get(self.code)
        if fix and MARK not in self.message:
            object.__setattr__(self, "message", fixed(self.message, fix))


def _states(d: Domain, obj: str) -> set[str] | None:
    tr = d.transitions.get(obj)
    if tr is None:
        return None
    prop = d.objects.get(obj).properties.get(tr.field) if obj in d.objects else None
    return set(prop.enum) if prop and prop.enum else None


def _resolve(d: Domain, obj: str, attrs: tuple[str, ...]) -> str | None:
    """Follow a path's attributes from an object type; return an error message or None."""
    cur = obj
    for i, a in enumerate(attrs):
        if cur not in d.objects:
            return None
        o = d.objects[cur]
        if a == "id":                      # every object has its id (the stream it lives in)
            if i != len(attrs) - 1:
                return f"'id' of {cur} is a string; it has no attribute '{attrs[i + 1]}'"
            return None
        if a in o.properties:
            if i != len(attrs) - 1:
                return f"'{a}' is a property of {cur}; it has no attribute '{attrs[i + 1]}'"
            return None
        link = next((n for n, l in d.links.items() if n == a and l.from_ == cur), None)
        if link is None:
            return f"{cur} has no property or link '{a}'"
        cur = d.links[link].to
    return None


def _item_type(d: Domain, node, obj: str | None, scope: dict[str, str | None]) -> str | None:
    """The object type a quantifier's list holds, when the declaration says it: a many-link
    (`target.sources`, `x.sources`) or `referrers('L')` (ADR-0059). None when unknown."""
    from ..expr.ast import Call, Literal
    if isinstance(node, Call) and node.name == "referrers" and node.args and isinstance(node.args[0], Literal):
        link = d.links.get(node.args[0].value)
        return link.from_ if link else None
    if isinstance(node, Path) and node.attrs:
        cur = obj if node.root in ("target", "new") else scope.get(node.root)
        for a in node.attrs:
            link = d.links.get(a)
            if cur is None or link is None or link.from_ != cur:
                return None
            cur = link.to
        return cur
    return None


def _object_type(d: Domain, node, obj: str | None, scope: dict[str, str | None]) -> str | None:
    """The type of the one object a path names (`target`, a bound item, or through links to one). None when it
    names none, or a list."""
    if not isinstance(node, Path):
        return None
    cur = obj if node.root in ("target", "new", "old") else scope.get(node.root)
    for a in node.attrs:
        link = d.links.get(a)
        if cur is None or link is None or link.from_ != cur or link.cardinality.endswith("-to-many"):
            return None
        cur = link.to
    return cur


def _moved(d: Domain) -> set[tuple[str, str]]:
    """The (object type, property) pairs some action changes: what it sets or creates, and a stage it moves."""
    out: set[tuple[str, str]] = set()
    for a in d.actions.values():
        if a.object_type is not None:
            out |= {(a.object_type, k.split(".", 1)[-1]) for e in a.effects for k in e.set or {}}
            out |= {(a.object_type, p) for p in a.params if a.creates}
    return out | {(obj, tr.field) for obj, tr in d.transitions.items()}


def _primitives(d: Domain, node, where: str, obj: str | None) -> list[Issue]:
    """The checks ADR-0059's functions need: bound names, paths from a bound item, and
    `referrers()` naming a link that points to the object the check is about."""
    from ..expr.ast import Arith, Call, Compare, ListLit, Literal, Logical, Neg, Not
    from ..expr.eval import QUANTIFIERS, ROOT_NAMES, bound_name
    from .reads import fields_read
    out: list[Issue] = []

    def walk(n, scope: dict[str, str | None]) -> None:
        match n:
            case Path() if n.root in scope and n.attrs and scope[n.root]:
                msg = _resolve(d, scope[n.root], n.attrs)
                if msg:
                    out.append(Issue("unknown-path", where, f"{n.dotted()}: {msg}"))
            case Call(name, args) if name in ("all", "any", "sum") or (name in QUANTIFIERS and len(args) == 3):
                b = bound_name(n)
                if b is None:
                    out.append(Issue("bad-quantifier", where, fixed(
                        "sum() takes (LIST, name, NUMBER), or (LIST, name, NUMBER, PREDICATE), with a bare name second",
                        "write it as sum(LIST, x, NUMBER) with a new bare name second") if name == "sum" else
                        f"{name}() takes (LIST, name, PREDICATE), with a bare name second"))
                    return
                if b in ROOT_NAMES or b in scope:
                    out.append(Issue("bad-quantifier", where, f"{name}(): {b!r} is already a name here; bind another"))
                walk(args[0], scope)
                item = _item_type(d, args[0], obj, scope)
                for a in args[2:]:
                    walk(a, {**scope, b: item})
                if name == "sum" and item in d.objects and not where.startswith("invariants."):
                    read = fields_read(d, n, {**scope, "target": obj})
                    own = {(t, p) for t, p in read or () if p is not None}
                    if own and not own & _moved(d):
                        out.append(Issue("sum-never-moves", where, f"the sum reads {', '.join(sorted(f'{t}.{p}' for t, p in own))}, "
                                         "and no action changes any of them, so what is done under this rule "
                                         "never shows in it", "warning"))
            case Call("referrers", args):
                link = d.links.get(args[0].value) if len(args) in (1, 2) and isinstance(args[0], Literal) else None
                if link is None:
                    out.append(Issue("unknown-link", where, "referrers() takes one declared link's name, in quotes, and may add the object "
                                     "the link names"))
                elif len(args) == 2 and isinstance(args[1], Path) and args[1].root in ("target", "new") and where.startswith("actions.") and ".with." not in where \
                        and (made := d.actions.get(where.split(".")[1])) is not None and made.creates:
                    out.append(Issue("referrers-on-create", where, f"referrers('{args[0].value}', {unparse(args[1])}): the object is not made "
                                     "yet when this is checked, so it names nothing and the action is always refused"))
                elif len(args) == 2:
                    walk(args[1], scope)
                    if (of := _object_type(d, args[1], obj, scope)) != link.to:
                        out.append(Issue("unknown-link", where, f"referrers('{args[0].value}', {unparse(args[1])}): that link points to "
                                         f"{link.to}, and `{unparse(args[1])}` is {'not one object' if of is None else of}"))
                elif obj and link.to != obj:
                    out.append(Issue("unknown-link", where, f"referrers('{args[0].value}'): that link points to "
                                     f"{link.to}, not {obj}"))
                inv_id = where.split(".", 1)[1] if where.startswith("invariants.") else None
                if inv_id is not None and any(i.id == inv_id and i.scope != "cross" for i in d.invariants):
                    out.append(Issue("referrers-in-invariant", where, "an invariant may not read referrers(): "
                                     "other objects can change without it being checked; use a precondition, or a "
                                     "cross invariant with a reservation (ADR-0015)"))
            case Call(_, args):
                for a in args:
                    walk(a, scope)
            case ListLit(items):
                for i in items:
                    walk(i, scope)
            case Not(o) | Neg(o):
                walk(o, scope)
            case Logical(_, a, b) | Compare(_, a, b) | Arith(_, a, b):
                walk(a, scope)
                walk(b, scope)

    walk(node, {})
    return out


def _unknown_root(d: Domain, p: Path, src: str) -> str:
    """A bare word that is a state or enum value was most likely quoted in YAML, which kept the
    quotes as its own (`'budget'` reads as the path `budget`)."""
    msg = f"unknown root '{p.root}' in {src!r}"
    if p.attrs:
        return msg
    owners = [f"{o}.{n}" for o, obj in d.objects.items() for n, prop in obj.properties.items()
              if prop.enum and p.root in prop.enum]
    if not owners:
        return msg
    return fixed(f"{msg}: '{p.root}' is a value of {', '.join(owners)}, and YAML dropped its quotes",
                 f"write it as \"'{p.root}'\", so the quotes reach the check")


def _check_expr(d: Domain, src: str, where: str, obj: str | None, params: set[str]) -> list[Issue]:
    try:
        node = parse(src)
    except ParseError as e:
        return [Issue("parse-error", where, str(e))]
    out = _primitives(d, node, where, obj)
    for p in paths_read(node):
        if p.root not in ROOTS:
            out.append(Issue("unknown-root", where, _unknown_root(d, p, src)))
        elif p.root in ("target", "new") and obj and p.attrs:
            msg = _resolve(d, obj, p.attrs)
            if msg:
                out.append(Issue("unknown-path", where, f"{p.dotted()}: {msg}"))
        elif p.root == "params" and p.attrs and p.attrs[0] not in params:
            out.append(Issue("unknown-param", where, f"{p.dotted()}: no such param"))
    return out


def _rules(d: Domain) -> list[Issue]:
    """Outcome rules (ADR-0048): each names a state or a property of a declared object, its roles
    are declared, and it covers at least one action."""
    from .rules import reaches
    out: list[Issue] = []
    for rid, r in d.rules.items():
        where = f"rules.{rid}"
        obj, _, part = r.on.partition(".")
        tr = d.transitions.get(obj)
        states = set(tr.matrix) | ({tr.initial} if tr and tr.initial else set()) if tr else set()
        props = set(d.objects[obj].properties) if obj in d.objects else set()
        if obj not in d.objects or not part:
            out.append(Issue("unknown-object", where, f"`on` names <Object>.<state or property>: '{r.on}'"))
            continue
        if part not in states and part not in props:
            out.append(Issue("unknown-path", where, f"{obj} has no state or property '{part}'"))
            continue
        froms = list(tr.matrix) if tr else [None]
        covered = [a for a in d.actions if any(r.on in reaches(d, a, f) for f in froms + [None])]
        if isinstance(r.requires, RuleRoles):
            for role in r.requires.roles:
                if d.roles and role not in d.roles:
                    out.append(Issue("unknown-role", where, f"unknown role '{role}'"))
        elif isinstance(r.requires, RuleCheck):      # read with the params of every action it covers
            params = {p for a in covered for p in d.actions[a].params}
            out += _check_expr(d, r.requires.check, f"{where}.requires.check", obj, params)
        if not covered:
            out.append(Issue("rule-covers-nothing", where, f"no action reaches {r.on}", "warning"))
    return out


def validate_domain(d: Domain) -> list[Issue]:
    issues: list[Issue] = []
    add = issues.append
    roles = set(d.roles)

    issues += _rules(d)

    for oname, o in d.objects.items():                       # observed facts (ADR-0069 §3)
        for pname, prop in o.properties.items():
            if prop.observed is None:
                continue
            by = d.actions.get(prop.observed.by)
            sets = {k.split(".", 1)[1] for e in (by.effects if by else []) for k in (e.set or {}) if k.startswith("target.")}
            if by is None or by.object_type != oname or pname not in sets:
                add(Issue("observed-by", f"objects.{oname}.properties.{pname}.observed",
                          f"`{prop.observed.by}` is not an action on {oname} that sets `target.{pname}`"))

    for name, link in d.links.items():
        for end in (link.from_, link.to):
            if end not in d.objects:
                add(Issue("unknown-object", f"links.{name}", f"unknown object '{end}'"))

    for name, a in d.actions.items():
        where = f"actions.{name}"
        if a.object_type not in d.objects:
            add(Issue("unknown-object", where, f"unknown object '{a.object_type}'"))
        for r in a.actor:
            role = r.role if isinstance(r, ActorRule) else r
            if roles and role not in roles and role not in RESERVED_ACTORS:
                add(Issue("unknown-role", where, f"unknown role '{role}'"))
            if isinstance(r, ActorRule) and r.where:
                issues += _check_expr(d, r.where, f"{where}.actor", a.object_type, set(a.params))
        if a.approvals is not None:
            held = {r.role if isinstance(r, ActorRule) else r for r in a.actor}
            for role in a.approvals.roles():
                if role not in held:
                    add(Issue("unknown-role", f"{where}.approvals",
                              f"approvals from '{role}', which may not take the action: add it to `actor`"))
        if a._declared_rationale:
            add(Issue("reserved-param", f"{where}.params.rationale",
                      "'rationale' is reserved on a decision action: every one takes it (ADR-0041)"))
        for pname in a.params:
            if pname in RESERVED_PARAMS:
                add(Issue("reserved-param", f"{where}.params.{pname}",
                          f"'{pname}' is reserved for every action's own arguments: {sorted(RESERVED_PARAMS)}"))
            elif not PARAM_NAME.fullmatch(pname):
                add(Issue("invalid-param-name", f"{where}.params.{pname}",
                          "a param name is letters, digits and underscores, not starting with a digit"))
        ids = [p.id for p in a.preconditions]
        if len(ids) != len(set(ids)):
            add(Issue("duplicate-id", where, "precondition ids must be unique"))
        for p in a.preconditions:
            issues += _check_expr(d, p.check, f"{where}.preconditions.{p.id}", a.object_type, set(a.params))
        roles_named = {r.role if isinstance(r, ActorRule) else r for r in a.actor}
        if roles_named and roles_named <= {UNASSIGNED}:
            add(Issue("unassigned-actor", f"{where}.actor", fixed(
                f"no one may take {name} yet: its actor is `{UNASSIGNED}`, the role an import names until a person "
                "says who acts, so the draft is not ready", "answer who may take it in the interview, and propose "
                "those roles as its actor"), severity="warning"))
        if "external:kernel" in roles_named and roles_named - {"external:kernel"}:
            add(Issue("mixed-external", f"{where}.actor",
                      "an action is either for `external:kernel` or for others: declare two actions"))
        for k, e in enumerate(a.effects):
            if e.call is not None:
                issues += _check_call(d, name, a, k, e)
                continue
            if e.create is not None:
                add(Issue("unsupported-effect", f"{where}.effects", f"create effects are not supported yet ({e.create})"))
            for key, value in (e.set or {}).items():
                if key.startswith("new.") and a.creates is None:
                    add(Issue("unsupported-effect", f"{where}.effects", f"{key}: `new.` is only valid in a create action"))
                attr = key.split(".", 1)[1] if key.startswith(("target.", "new.")) else key
                msg = _resolve(d, a.object_type, tuple(attr.split("."))) if a.object_type in d.objects else None
                if msg:
                    add(Issue("unknown-path", f"{where}.effects", f"{key}: {msg}"))
                if isinstance(value, str):  # effect values are check-language expressions
                    issues += _check_expr(d, value, f"{where}.effects.{key}", a.object_type, set(a.params))
        if a.creates is not None and a.creates in d.objects:
            issues += _unset_on_create(d, name, a, where)
        states = _states(d, a.object_type)
        if a.applies_in and states is not None:
            for s in a.applies_in:
                if s not in states:
                    add(Issue("unknown-state", f"{where}.applies_in", f"unknown state '{s}'"))

    for obj, tr in d.transitions.items():
        where = f"transitions.{obj}"
        if obj not in d.objects:
            add(Issue("unknown-object", where, f"unknown object '{obj}'"))
            continue
        prop = d.objects[obj].properties.get(tr.field)
        if prop is None or not prop.enum:
            add(Issue("bad-state-field", where, f"'{tr.field}' must be an enum property of {obj}"))
            continue
        states = set(prop.enum)
        if tr.initial and tr.initial not in states:
            add(Issue("unknown-state", where, f"initial state '{tr.initial}' is not in {sorted(states)}"))
        for state, cells in tr.matrix.items():
            if state not in states:
                add(Issue("unknown-state", f"{where}.matrix.{state}", f"unknown state '{state}'"))
            for action, cell in cells.items():
                cw = f"{where}.matrix.{state}.{action}"
                if action not in d.actions:
                    add(Issue("unknown-action", cw, f"unknown action '{action}'"))
                elif d.actions[action].object_type != obj:
                    add(Issue("wrong-object", cw, f"action '{action}' targets {d.actions[action].object_type}, not {obj}"))
                if isinstance(cell, ByRole):
                    targets = [c for c in cell.by_role.values() if isinstance(c, str)]
                    for role in cell.by_role:
                        if roles and role not in roles:
                            add(Issue("unknown-role", cw, f"unknown role '{role}'"))
                else:
                    targets = [cell.to] if isinstance(cell, Target) else ([] if isinstance(cell, Deny) else [cell])
                for target in targets:
                    if target not in RESERVED_CELLS and target not in states:
                        add(Issue("unknown-state", cw, f"target state '{target}' is not in {sorted(states)}"))
        missing = [s for s in sorted(states) if s not in tr.matrix]
        if missing:
            add(Issue("missing-row", where, f"no matrix row for states {missing} (treated as undecided)", "warning"))
        # Only actions on an existing object (`target`) have a cell per source state. Actions
        # that `create` the object have no source state, so they are not matrix columns.
        obj_actions = sorted(n for n, a in d.actions.items() if a.target == obj)
        for state in sorted(set(tr.matrix) & states):
            absent = [a for a in obj_actions if a not in tr.matrix[state]]
            if absent:
                add(Issue("missing-cell", f"{where}.matrix.{state}",
                          f"no cell for {absent} (treated as undecided: denied and listed)", "warning"))

    for inv in d.invariants:
        where = f"invariants.{inv.id}"
        if inv.on not in d.objects:
            add(Issue("unknown-object", where, f"unknown object '{inv.on}'"))
        issues += _check_expr(d, inv.check, where, inv.on if inv.on in d.objects else None, set())
    ids = [i.id for i in d.invariants]
    if len(ids) != len(set(ids)):
        add(Issue("duplicate-id", "invariants", "invariant ids must be unique"))

    seen: set[str] = set()
    for i, fx in enumerate(d.world.fixtures):
        if len(fx) != 1:
            add(Issue("bad-fixture", f"world.fixtures[{i}]", "a fixture has exactly one object type key"))
            continue
        ((obj, data),) = fx.items()
        if obj not in d.objects:
            add(Issue("unknown-object", f"world.fixtures[{i}]", f"unknown object '{obj}'"))
        fid = data.get("id")
        if not fid:
            add(Issue("bad-fixture", f"world.fixtures[{i}]", "a fixture needs an id"))
        elif fid in seen:
            add(Issue("duplicate-id", f"world.fixtures[{i}]", f"duplicate fixture id '{fid}'"))
        seen.add(fid)

    for sc in d.scenarios:
        for j, st in enumerate(sc.steps):
            if st.do and st.do not in d.actions:
                add(Issue("unknown-action", f"scenarios.{sc.id}.steps[{j}]", f"unknown action '{st.do}'"))
            role = st.actor.get("role")
            if role == "system":                 # the host's step: an action `system` may take
                if not any((r.role if isinstance(r, ActorRule) else r) == "system"
                           for a in d.actions.values() for r in a.actor):
                    add(Issue("unknown-role", f"scenarios.{sc.id}.steps[{j}]", fixed(
                        "a step taken by `system`, but no action names `system` in its actor rule",
                        "add `system` to the actor of the action the host takes, or give the step a declared role")))
            elif role and roles and role not in roles:
                add(Issue("unknown-role", f"scenarios.{sc.id}.steps[{j}]", f"unknown role '{role}'"))
    for name, h in d.handoffs.items():
        where = f"handoffs.{name}"
        a = d.actions.get(h.when.action)
        if a is None:
            add(Issue("unknown-action", f"{where}.when", f"unknown action '{h.when.action}'"))
            continue
        obj = a.object_type
        issues += _check_expr(d, h.target, f"{where}.target", obj, set(a.params))
        for p, src in h.params.items():
            issues += _check_expr(d, src, f"{where}.params.{p}", obj, set(a.params))
    issues += _system_actions(d)
    issues += _operations(d)
    issues += _reservations(d)
    return issues


def _reservations(d: Domain) -> list[Issue]:
    """A reservation (ADR-0062 §2): on an object with stages, `while_in` its stages, a key that
    reads the object, and `blocks` actions on the type the key names; an invariant's `enforced_by`
    names one."""
    out: list[Issue] = []
    for rid, r in d.reservations.items():
        where = f"reservations.{rid}"
        tr = d.transitions.get(r.on)
        if r.on not in d.objects or tr is None:
            out.append(Issue("unknown-object", where, f"a reservation is on an object with stages; '{r.on}' has none"))
            continue
        stages = set(tr.matrix) | ({tr.initial} if tr.initial else set())
        for st in r.while_in:
            if st not in stages:
                out.append(Issue("unknown-state", f"{where}.while_in", f"{r.on} has no stage '{st}'"))
        out += _check_expr(d, r.key, f"{where}.key", r.on, set())
        keyed = _keyed_type(d, r)
        for a in r.blocks:
            act = d.actions.get(a)
            if act is None:
                out.append(Issue("unknown-action", f"{where}.blocks", f"unknown action '{a}'"))
            elif keyed is not None and act.object_type != keyed:
                out.append(Issue("wrong-object", f"{where}.blocks", f"{a} acts on {act.object_type}, but the key "
                                 f"names a {keyed}"))
    for inv in d.invariants:
        if inv.enforced_by is not None and inv.enforced_by not in d.reservations:
            out.append(Issue("unknown-reservation", f"invariants.{inv.id}.enforced_by",
                             f"no reservation '{inv.enforced_by}'"))
    return out


def _keyed_type(d: Domain, r) -> str | None:
    """The object type whose id the key names: a link of `on`, read as `target.<link>`."""
    m = re.fullmatch(r"\s*target\.([A-Za-z_][A-Za-z0-9_]*)\s*", r.key)
    link = d.links.get(m.group(1)) if m else None
    return link.to if link is not None and link.from_ == r.on else None


def _operations(d: Domain) -> list[Issue]:
    """An operation's steps (ADR-0060 §2): declared actions on existing objects, taken by
    `system`, with targets and params that read only the operation's `params`."""
    out: list[Issue] = []
    roles = set(d.roles)
    for name, op in d.operations.items():
        where = f"operations.{name}"
        for r in op.actor:
            if roles and r not in roles:
                out.append(Issue("unknown-role", f"{where}.actor", f"unknown role '{r}'"))
        for p, spec in op.params.items():
            if spec.ref and spec.ref not in d.objects:
                out.append(Issue("unknown-object", f"{where}.params.{p}", f"unknown object '{spec.ref}'"))
        for k, step in enumerate(op.steps):
            sw = f"{where}.steps[{k}]"
            a = d.actions.get(step.do)
            if a is None:
                out.append(Issue("unknown-action", f"{sw}.do", f"unknown action '{step.do}'"))
                continue
            if a.creates:
                out.append(Issue("wrong-object", f"{sw}.do", f"{step.do} creates an object; a step writes one "
                                 "that exists"))
            if not any((r.role if isinstance(r, ActorRule) else r) == "system" for r in a.actor):
                out.append(Issue("not-system", f"{sw}.do", f"{step.do} does not name `system` in its actor rule, "
                                 "so the operation's worker could never take it"))
            allowed = {"params", "actor"} | ({"item"} if step.for_each else set())
            exprs = [(step.target, f"{sw}.target"), *((v, f"{sw}.params.{p}") for p, v in step.params.items())]
            if step.from_ is not None:                            # a fan-out step (ADR-0066 §3)
                exprs.append((step.from_, f"{sw}.from"))
                ref = op.params.get(step.from_[len("params."):]) if step.from_.startswith("params.") else None
                out += _check_expr(d, step.for_each or "", f"{sw}.for_each", ref.ref if ref else None, set(op.params))
            for src, at in exprs:
                out += [i for i in _check_expr(d, src, at, None, set(op.params))    # `item`: reported below
                        if not (i.code == "unknown-root" and "unknown root 'item'" in i.message)]
                try:
                    roots = {pth.root for pth in paths_read(parse(src))}
                except ParseError:
                    continue
                for r in sorted(roots - allowed):
                    out.append(Issue("unknown-root", at, f"a step reads only {', '.join(f'`{x}`' for x in sorted(allowed))}, "
                                     f"not '{r}'" + ("; `item` is bound only in a step with `for_each`" if r == "item" else "")))
            for p in step.params:
                if p not in a.params:
                    out.append(Issue("unknown-param", f"{sw}.params.{p}", f"{step.do} has no param '{p}'"))
            missing = [p for p, spec in a.params.items() if not spec.optional and p not in step.params]
            if missing:
                out.append(Issue("needs-params", f"{sw}.params", f"{step.do} needs {', '.join(missing)}"))
    return out


def _system_action(d: Domain, do: str, obj: str | None, where: str) -> list[Issue]:
    """What a timer's or a reaction's action must be: declared, on the object it reaches, taken by
    `system`, and with no param it would have to make up (ADR-0059)."""
    a = d.actions.get(do)
    if a is None:
        return [Issue("unknown-action", f"{where}.do", f"unknown action '{do}'")]
    out = []
    if obj and a.object_type != obj:
        out.append(Issue("wrong-object", f"{where}.do", f"{do} acts on {a.object_type}, not {obj}"))
    if a.creates:
        out.append(Issue("wrong-object", f"{where}.do", f"{do} creates an object; a timer or reaction acts on one"))
    if not any((r.role if isinstance(r, ActorRule) else r) == "system" for r in a.actor):
        out.append(Issue("not-system", f"{where}.do", f"{do} does not name `system` in its actor rule, so "
                         "the system could never take it"))
    required = [n for n, p in a.params.items() if not p.optional]
    if required:
        out.append(Issue("needs-params", f"{where}.do", f"{do} needs {', '.join(required)}, which nobody gives "
                         "the system"))
    return out


def _system_actions(d: Domain) -> list[Issue]:
    out: list[Issue] = []
    for tid, t in d.timers.items():
        where = f"timers.{tid}"
        tr = d.transitions.get(t.on)
        if t.on not in d.objects or tr is None:
            out.append(Issue("unknown-object", where, f"a timer is on an object with stages; '{t.on}' has none"))
            continue
        stages = set(tr.matrix) | ({tr.initial} if tr.initial else set())
        if t.in_state not in stages:
            out.append(Issue("unknown-state", f"{where}.in_state", f"{t.on} has no stage '{t.in_state}'"))
        out += _system_action(d, t.do, t.on, where)
        cell = tr.matrix.get(t.in_state, {}).get(t.do)
        if t.do in d.actions and cell in (None, "n/a"):
            out.append(Issue("timer-never-fires", f"{where}.do", f"{t.do} is not applicable in {t.in_state}, so the "
                             "timer could never fire"))
        if t.after.field is not None:
            prop = d.objects[t.on].properties.get(t.after.field)
            if prop is None or prop.type not in ("number", "integer"):
                out.append(Issue("unknown-path", f"{where}.after", f"{t.on}.{t.after.field} is not a number property"))
    for rid, r in d.reactions.items():
        where = f"reactions.{rid}"
        if r.on not in d.objects:
            out.append(Issue("unknown-object", where, f"unknown object '{r.on}'"))
            continue
        out += [i for i in _check_expr(d, r.when, f"{where}.when", r.on, set())    # `old`: only here
                if not (i.code == "unknown-root" and "'old'" in i.message)]
        reached = None
        m = re.fullmatch(r"""referrers\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)""", r.to.strip())
        if m:
            link = d.links.get(m.group(1))
            if link is None or link.to != r.on:
                out.append(Issue("unknown-link", f"{where}.to", f"referrers('{m.group(1)}') needs a link that points "
                                 f"to {r.on}"))
            else:
                reached = link.from_
        else:
            link = d.links.get(r.to.strip())
            if link is None or link.from_ != r.on:
                out.append(Issue("unknown-link", f"{where}.to", f"`to` is referrers('LINK') or a link of {r.on}; "
                                 f"'{r.to}' is neither"))
            else:
                reached = link.to
        out += _system_action(d, r.do, reached, where)
    return out


def check_handoffs(sender: Domain, published: dict[str, tuple[Domain, int]]) -> list[Issue]:
    """The compile-time contract of each handoff against the receiving domain's published
    interface (ADR-0022). `published` maps a domain name to (its declaration, its interface
    major version). A removal or rename on the receiving side breaks the handoff here."""
    out: list[Issue] = []
    for name, h in sender.handoffs.items():
        where = f"handoffs.{name}"
        pub = published.get(h.to.domain)
        if pub is None:
            out.append(Issue("unknown-domain", f"{where}.to", f"no published domain '{h.to.domain}'"))
            continue
        recv, major = pub
        want = int(h.to.interface.split(".")[0])
        if want != major:
            out.append(Issue("interface-major", f"{where}.to",
                             f"targets {h.to.domain} {h.to.interface}, published interface is {major}.x"))
        ra = recv.actions.get(h.to.action)
        if ra is None:
            out.append(Issue("unknown-action", f"{where}.to", f"{h.to.domain} has no action '{h.to.action}'"))
            continue
        roles = {r.role if isinstance(r, ActorRule) else r for r in ra.actor}
        if "system" not in roles:
            out.append(Issue("handoff-actor", f"{where}.to",
                             f"{h.to.domain}.{h.to.action} must allow `system` in its actor rule"))
        if ra.requires == "human":
            out.append(Issue("handoff-actor", f"{where}.to",
                             f"{h.to.domain}.{h.to.action} requires a person; a handoff acts as `system`"))
        for p in h.params:
            if p not in ra.params:
                out.append(Issue("unknown-param", f"{where}.params.{p}", f"{h.to.domain}.{h.to.action} has no param '{p}'"))
        for p, spec in ra.params.items():
            if not spec.optional and p not in h.params:
                out.append(Issue("missing-param", f"{where}.params", f"{h.to.domain}.{h.to.action} requires '{p}'"))
            elif p in h.params and (t := _static_type(sender, h, p)) and not _compatible(t, spec):
                out.append(Issue("param-type", f"{where}.params.{p}",
                                 f"maps a {t} to {h.to.domain}.{h.to.action}.{p}"))
    return out


def _static_type(d: Domain, h, param: str) -> str | None:
    """The type of a mapping that is a literal or a direct property path, when known."""
    try:
        node = parse(h.params[param])
    except ParseError:
        return None
    from ..expr.ast import Literal as Lit
    if isinstance(node, Lit):
        v = node.value
        return ("boolean" if isinstance(v, bool) else "integer" if isinstance(v, int)
                else "number" if isinstance(v, float) else "string" if isinstance(v, str) else None)
    if isinstance(node, Path) and node.root == "target" and len(node.attrs) == 1:
        a = d.actions.get(h.when.action)
        obj = d.objects.get(a.object_type) if a else None
        prop = obj.properties.get(node.attrs[0]) if obj else None
        if prop is not None:
            return "string" if prop.enum else prop.type
        if node.attrs[0] == "id":
            return "string"
    if isinstance(node, Path) and node.root == "actor" and node.attrs == ("id",):
        return "string"
    return None


def _compatible(t: str, spec) -> bool:
    if spec.many:
        return False
    if spec.ref is not None or spec.enum is not None:
        return t == "string"
    return t == spec.type or (t == "integer" and spec.type == "number")


def _unset_on_create(d: Domain, name: str, a: Any, where: str) -> list[Issue]:
    """A creating action must set every required property: from a required param of the same
    name, or an effect. Otherwise it makes objects without it (#86: Commits without
    `domain_id`). A warning, so a declaration already running with it can still be fixed."""
    tr = d.transitions.get(a.creates)
    set_by_effects = {k.split(".", 1)[1] if k.startswith(("target.", "new.")) else k
                      for e in a.effects for k in (e.set or {})}
    out = []
    for prop, spec in d.objects[a.creates].properties.items():
        if spec.optional or prop == "id" or (tr is not None and prop == tr.field):
            continue
        given = prop in a.params and not a.params[prop].optional
        if not given and prop not in set_by_effects:
            how = "an optional param" if prop in a.params else "nothing"
            out.append(Issue("unset-on-create", f"{where}.params", f"{name} creates a {a.creates} without its "
                             f"required `{prop}` ({how} sets it): make the param required, set it in an "
                             "effect, or make the property optional", severity="warning"))
    return out


def _check_call(d: Domain, name: str, a, k: int, e) -> list[Issue]:
    """A kernel-service call (ADR-0028): the service, its inputs, and the reply action."""
    from ..kernel import CATALOG, KERNEL, UPSTREAM, service
    out: list[Issue] = []
    where = f"actions.{name}.effects[{k}]"
    svc = service(e.call)
    if svc is None and e.call.startswith(UPSTREAM):
        # An upstream tool (ADR-0052): checked in full when toprope-proxy starts with its binding.
        return [Issue("upstream-service", where, f"'{e.call}' is a tool of an upstream MCP server; toprope-proxy "
                      "checks its inputs and reply against the server when it starts", severity="warning")]
    if svc is None:
        return [Issue("unknown-service", where, f"no kernel service '{e.call}' (one of {sorted(CATALOG)})")]
    for i in svc.required():
        if i not in e.with_:
            out.append(Issue("missing-input", f"{where}.with", f"{e.call} needs '{i}'"))
    for i, src in e.with_.items():
        if i not in svc.inputs:
            out.append(Issue("unknown-input", f"{where}.with.{i}", f"{e.call} has no input '{i}'"))
        out += _check_expr(d, src, f"{where}.with.{i}", a.object_type, set(a.params))
    r = d.actions.get(e.reply)
    if r is None:
        return out + [Issue("unknown-reply", f"{where}.reply", f"no action '{e.reply}'")]
    if r.creates is not None:
        # A reply may create an object (ADR-0029: a Commit) when the service returns its `id`.
        if "id" not in svc.fields():
            out.append(Issue("reply-target", f"{where}.reply",
                             f"{e.reply} creates an object, but {e.call} returns no `id` for it"))
    elif r.object_type != a.object_type:
        out.append(Issue("reply-target", f"{where}.reply",
                         f"{e.reply} must target {a.object_type}, the object that called {e.call}"))
    if KERNEL not in {x.role if isinstance(x, ActorRule) else x for x in r.actor}:
        out.append(Issue("reply-actor", f"{where}.reply", f"{e.reply} must allow `{KERNEL}`"))
    fields = svc.fields()
    for p, spec in r.params.items():
        if p not in fields:
            out.append(Issue("reply-param", f"actions.{e.reply}.params.{p}",
                             f"{e.call} returns no '{p}' (it returns {sorted(fields)})"))
        elif not _reply_type_ok(spec, fields[p]):
            out.append(Issue("reply-param-type", f"actions.{e.reply}.params.{p}",
                             f"{e.call} returns '{p}' as a {fields[p]}"))
    return out


def _reply_type_ok(spec, field: str) -> bool:
    if field == "strings":
        return spec.many and spec.type == "string" and not (spec.ref or spec.enum)
    return not (spec.many or spec.ref or spec.enum) and spec.type == field
