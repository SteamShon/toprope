"""What a refused command says to do: the interpreter's gate refusals, with their fix (ADR-0053 §5,
which amends ADR-0049 §5).

The reasons a domain declares (a precondition's, a rule's, a matrix deny's, an invariant's) are the
domain's words: they are kept exactly, and a generic fix follows them (`fixed(…, verbatim=True)`).
A refusal only a person can resolve says to ask one; *how* a person takes the step is the
deployment's business, not the domain's, so it is added only when the caller is not a person and the
deployment names a route (`route`: for the self domains, `person_route:` in `toprope.yaml`, the human
request of ADR-0039). The harness and the TLA replay build the reason they expect with the same
functions, so the reasons stay one text.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..decl.models import RESERVED_ACTORS, ActorRule, ByRole, Deny, Domain, Target
from ..errors import fixed
from ..expr import parse, paths_read

@dataclass(frozen=True)
class Hidden:
    """A value the caller may not read (ADR-0073 §3), and the roles the declaration lets read it."""
    roles: tuple[str, ...] | None = None


ALLOWED = "take an action that `allowed` (CLI) or `allowed_actions` (MCP) lists for it"


def _via(route: str | None, kind: str = "agent") -> str:
    """How a person takes it, where the deployment says so; never told to a person themselves."""
    return f": {route}" if route and kind != "person" else ""


def _roles(rules: Any) -> str:
    out = [f"{r.role} where {r.where}" if isinstance(r, ActorRule) and r.where
           else (r.role if isinstance(r, ActorRule) else str(r)) for r in rules]
    if not out:
        return "no role yet"
    return f"the role {out[0]}" if len(out) == 1 else f"one of the roles {', '.join(out)}"


def by_person(action: str, route: str | None = None) -> str:
    return fixed(f"Only a person can {action}.", f"ask a person to take it{_via(route)}")


def not_allowed(who: str, action: str, rules: Any, kind: str = "person", route: str | None = None) -> str:
    """An actor without a role (or relation) the action allows."""
    return fixed(f"{who} may not {action}.", f"ask a person with {_roles(rules)} to take it{_via(route, kind)}")


def principal_not_allowed(principal: str, action: str, rules: Any, route: str | None = None) -> str:
    return fixed(f"Principal {principal} may not {action}.",
                 f"ask a person with {_roles(rules)} to take it{_via(route)}")


# -- the matrix (docs/semantics.md step 5) ------------------------------------------------------
def resolve(d: Domain, obj: str, state: Any, action: str, roles: Sequence[Sequence[str]]) -> Any:
    """A cell for the callers, each given by its roles (an agent and its principal): a target
    state, a Deny, "n/a" or "undecided". A `by_role` cell allows only if every role a caller holds
    that it lists allows the same target; otherwise the most restrictive outcome wins: deny, then
    n/a, then undecided (ADR-0021). The interpreter's `cell` is this."""
    c = d.transitions[obj].matrix.get(state, {}).get(action, "undecided")
    if isinstance(c, Target):
        return c.to
    if not isinstance(c, ByRole):
        return c
    outcomes: list[Any] = []
    for held in roles:
        outcomes += [c.by_role[r] for r in held if r in c.by_role] or ["n/a"]
    denies = [o for o in outcomes if isinstance(o, Deny)]
    if denies:
        return denies[0]
    for special in ("n/a", "undecided"):
        if special in outcomes:
            return special
    targets = {o.to if isinstance(o, Target) else o for o in outcomes}
    return targets.pop() if len(targets) == 1 else Deny(deny="Roles disagree on this transition.")


def _moves(c: Any) -> bool:
    return isinstance(c, (str, Target)) and c not in ("n/a", "undecided")


def _where(d: Domain, obj: str, action: str, roles: Sequence[Sequence[str]], state: Any) -> tuple[list[str], str]:
    """The roles the action applies for in this state (when the callers' roles are the cause), and
    the states it applies in for the callers."""
    tr = d.transitions[obj]
    mine = [s for s in tr.matrix if _moves(resolve(d, obj, s, action, roles))]
    cell = tr.matrix.get(state, {}).get(action)
    others = sorted(r for r, o in cell.by_role.items() if _moves(o)) if isinstance(cell, ByRole) else []
    return others, " or ".join(mine) or "no state, for your roles"


def not_applicable(d: Domain, obj: str, state: Any, action: str, roles: Sequence[Sequence[str]]) -> str:
    others, mine = _where(d, obj, action, roles, state)
    if others:
        return fixed(f"Not applicable when {state}.", f"{action} applies when the {obj} is {state} for "
                                                      f"{', '.join(others)}: ask a person with that role to take it")
    return fixed(f"Not applicable when {state}.", f"{action} applies when the {obj} is {mine}; move the {obj} "
                                                  f"there first, or {ALLOWED}")


def undecided(obj: str, state: Any, action: str) -> str:
    return fixed("Undecided.", f"the declaration has not decided `{action}` when the {obj} is {state}: decide that "
                               f"cell of {obj}'s transition matrix in the declaration (a person confirms it)")


def matrix_denied(d: Domain, obj: str, state: Any, action: str, reason: str,
                  roles: Sequence[Sequence[str]]) -> str:
    """A matrix cell that denies, in the domain's words."""
    others, mine = _where(d, obj, action, roles, state)
    if others:
        return fixed(reason, f"{action} applies when the {obj} is {state} for {', '.join(others)}: ask a person "
                             "with that role to take it", verbatim=True)
    return fixed(reason, f"{action} applies when the {obj} is {mine}; move the {obj} there first, or {ALLOWED}",
                 verbatim=True)


def _layer(reason: str, fix: str, layer: tuple[str, str] | None) -> tuple[str, str]:
    """A rule a policy added names its layer, and whom to ask to change it (ADR-0069)."""
    if layer is None:
        return reason, fix
    policy, rid = layer
    return f"{reason} [policy:{policy}/{rid}]", f"{fix}; the rule is policy {policy}'s, so its owner can change it"


def _named(ids: Sequence[str]) -> str:
    return f" ({', '.join(ids[:5])}{f' and {len(ids) - 5} more' if len(ids) > 5 else ''})" if ids else ""


def not_recorded(reason: str, obj: str, ids: Sequence[str], layer: tuple[str, str] | None = None) -> str:
    """A rule ranges over objects of which some are not recorded here (ADR-0077)."""
    named = _named(ids)
    return fixed(*_layer(f"{reason} It cannot be told: some objects it ranges over are not recorded here as a {obj}{named}.",
                         f"have them recorded first (behind a proxy, a person runs `toprope-proxy --sync`, if the "
                         f"binding's `sync` has {obj}), or take them off the list that names them", layer), verbatim=True)


def fan_out_not_recorded(k: int, name: str, obj: str, ids: Sequence[str]) -> str:
    """A fan-out's list names objects that are not recorded here, so no further item is taken (ADR-0078)."""
    return fixed(f"step {k} of {name} stops, and takes no more objects: some that its list names are not recorded here as a {obj}{_named(ids)}",
                 f"have them recorded (behind a proxy, a person runs `toprope-proxy --sync`, if the binding's `sync` has {obj}), "
                 "or take them off the list, then go on with the same run")


def rule_unmet(reason: str, requires: Any, kind: str = "person", route: str | None = None,
               layer: tuple[str, str] | None = None, d: Domain | None = None) -> str:
    """An outcome rule (ADR-0048) the actor does not meet, in the domain's words."""
    if requires == "human":
        fix = f"ask a person to take it{_via(route, kind)}"
    elif getattr(requires, "check", None) is not None:          # a `check` rule (ADR-0048 §1)
        fix = (f"the action is allowed when `{_declared(d, requires.check)}` holds{_here(d, requires.check)}; "
               f"{_what_to_change(requires.check)}")
    else:
        fix = f"ask a person with {_roles(list(getattr(requires, 'roles', ()) or ()))} to take it{_via(route, kind)}"
    return fixed(*_layer(reason, fix, layer), verbatim=True)


def _check(d: Domain | None, check: str) -> str:
    """The check, quoted, so the caller sees what must hold. It is quoted even when it reads a value
    the caller may not read: the rule is the domain's, only the value is hidden (ADR-0073 §3)."""
    return f"`{_declared(d, check)}`"


def _declared(d: Domain | None, check: str) -> str:
    """The check as the declaration wrote it, before settings were put in (ADR-0069 §2)."""
    return (getattr(d, "_declared", None) or {}).get(check, check) if d is not None else check


def _here(d: Domain | None, check: str) -> str:
    """The value of each setting the check reads, for this operator."""
    from ..decl.settings import REF
    written = _declared(d, check)
    if written == check or d is None:
        return ""
    names = list(dict.fromkeys(REF.findall(written)))
    vals = ", ".join(f"settings.{n} is {_value(d.settings[n].value)}" for n in names if n in d.settings)
    return f" (here {vals})" if vals else ""


def _value(v: Any) -> str:
    return ("true" if v else "false") if isinstance(v, bool) else str(v)


def _now(d: Domain | None, values: Sequence[tuple[str, Any]]) -> str:
    """What the target holds now, for each target path the failed check read, so the caller can
    fix its params without guessing (item 3 round 2). A value the caller may not read is named as
    hidden, with who may read it (ADR-0073 §3)."""
    if not values:
        return ""
    return "; now " + ", ".join(_shown(p, v) for p, v in values)


def _shown(path: str, v: Any) -> str:
    if not isinstance(v, Hidden):
        return f"{path} is {_value(v)}"
    return f"{path} is hidden from you" + (f" (readable by: {', '.join(v.roles)})" if v.roles else "")


def _what_to_change(check: str) -> str:
    """What the caller can change so the check holds. A check about who acts (`actor.*`) is not met by
    other params, or by the caller changing the object: it needs someone else (item 3 round 4)."""
    roots = {p.root for p in paths_read(parse(check))}  # the loader parsed it already
    if "actor" not in roots:
        return "change the object or the params first"
    ask = "ask someone for whom it holds to take it"
    return f"change the params first, or {ask}" if "params" in roots else ask


def _to(cell: Any) -> str | None:
    """Where a plain matrix cell moves the object; None for a deny, `n/a`, `undecided` or a by-role cell."""
    if isinstance(cell, Target):
        return cell.to
    return cell if isinstance(cell, str) and cell not in ("n/a", "undecided") else None


def _instead(d: Domain | None, action: str, at: tuple[str, Any] | None) -> str:
    """Other actions that move the object, from where it is, to where this action would, taken by
    other actors: the way on when the params are not what is wrong, e.g. a person's approval for a
    step a rule may not take (item 3 round 3). An action that keeps the object where it is names none."""
    if d is None or at is None or at[0] not in d.transitions or action not in d.actions:
        return ""
    obj, state = at
    row = d.transitions[obj].matrix.get(state, {})
    to = _to(row.get(action))
    if to is None or to == state:
        return ""
    mine = list(d.actions[action].actor)
    alts = [(n, d.actions[n].actor) for n, c in row.items()
            if n != action and n in d.actions and _to(c) == to and list(d.actions[n].actor) != mine
            and any((r.role if isinstance(r, ActorRule) else r) not in RESERVED_ACTORS for r in d.actions[n].actor)]
    return "".join(f", or have someone with {_roles(actor)} take `{n}`, which also moves the {obj} to {to}"
                   for n, actor in alts)


def precondition(reason: str, check: str, d: Domain | None = None, layer: tuple[str, str] | None = None,
                 now: Sequence[tuple[str, Any]] = (), action: str = "", at: tuple[str, Any] | None = None) -> str:
    """A precondition that does not hold, in the domain's words. `at` is the target's object type
    and state, for naming another way to the same state."""
    return fixed(*_layer(reason, f"the action is allowed when {_check(d, check)} holds{_here(d, check)}"
                                 f"{_now(d, now)}; {_what_to_change(check)}{_instead(d, action, at)}",
                         layer), verbatim=True)


def invariant(reason: str, check: str, d: Domain | None = None, layer: tuple[str, str] | None = None) -> str:
    """An invariant the result would break, in the domain's words."""
    return fixed(*_layer(reason, f"the result must keep {_check(d, check)} true{_here(d, check)}; change the "
                                 "params or the object first", layer), verbatim=True)


def stale(obj: str, prop: str, by: str, age: float | None) -> str:
    """A rule reads an observed value that is too old to trust, or was never recorded (ADR-0069 §3)."""
    when = "has never been recorded" if age is None else f"was recorded {_age(age)} ago, longer than it holds"
    return fixed(f"{obj}.{prop} {when}, and a rule reads it", f"record it again with `{by}`, then retry")


def _age(seconds: float) -> str:
    if seconds >= 86400:
        return f"{seconds / 86400:.1f} days"
    if seconds >= 3600:
        return f"{seconds / 3600:.1f} hours"
    return f"{seconds / 60:.0f} minutes"
