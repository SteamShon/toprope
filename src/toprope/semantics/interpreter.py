"""The model interpreter: the oracle for every generated surface (docs/semantics.md §2).

`decide()` is pure. Given the current projected state and a command, it returns what should
happen: an outcome and the events to append. It never touches a store. Steps 1-3 (identity,
idempotency, load) and step 11 (append with retry) belong to the caller (`ReferenceModel`,
later `Execution`). Approvals (step 7) and reservations (step 8) arrive with ADR-0015 in M0b.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..decl.models import Action, ActorRule, Deny, Domain, Invariant
from ..decl.reads import fields_read
from ..expr import Call, Env, EvalError, Linked, NotRecorded, evaluate, parse, paths_read
from ..expr.text import nodes, unparse
from ..errors import fixed
from ..kernel import service as kernel_service
from . import refusals
from .types import Actor, Command, Event, Grant, Outcome

# lookup(oid) -> (object type, state) or None
Lookup = Callable[[str], "tuple[str, dict[str, Any]] | None"]


class ObjectView(Mapping):
    """An object's state where link fields resolve to the linked objects' state."""

    def __init__(self, domain: Domain, obj_type: str, state: Mapping[str, Any], lookup: Lookup,
                 partial: bool = False):
        """`partial`: a quantifier may speak of the recorded objects alone. Only for a comparison of
        two declarations on their examples; never where something is decided."""
        self._d, self._t, self._s, self._lookup, self._partial = domain, obj_type, state, lookup, partial

    def _link(self, name: str):
        link = self._d.links.get(name)
        return link if link is not None and link.from_ == self._t else None

    def __getitem__(self, key: str) -> Any:
        if key not in self._s:
            raise KeyError(key)
        v = self._s[key]
        link = self._link(key)
        if link is None or v is None:
            return v
        if isinstance(v, list):
            # Dangling or wrong-type ids are dropped, so count(XS) never counts them, and kept as
            # `missing`, so a quantifier refuses rather than speak of a part (ADR-0077).
            got = [(i, self._view(link.to, i)) for i in v]
            missing = () if self._partial else tuple(dict.fromkeys(str(i) for i, x in got if x is None))
            return Linked([x for _, x in got if x is not None], link.to, missing, self._t)
        return self._view(link.to, v)

    def _view(self, obj_type: str, oid: str) -> Any:
        found = self._lookup(oid)
        if found is None or found[0] != obj_type:
            return None
        return ObjectView(self._d, obj_type, found[1], self._lookup, self._partial)

    def __iter__(self):
        return iter(self._s)

    def __len__(self) -> int:
        return len(self._s)


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    events: tuple[Event, ...]      # domain + decision events to append at the loaded version
    attempts: tuple[Event, ...]    # DeniedAttempt / InvariantGuardTriggered (attempts stream)


def _unstorable(v: Any) -> str | None:
    """Walk a value like the store codec does; say why it cannot be stored, if it cannot."""
    if isinstance(v, float) and not math.isfinite(v):
        return "must contain only finite numbers"
    if isinstance(v, str) and "\x00" in v:
        return "must not contain NUL characters"
    if isinstance(v, dict):
        return next((w for k, x in v.items() for w in (_unstorable(k), _unstorable(x)) if w), None)
    if isinstance(v, (list, tuple)):
        return next((w for x in v if (w := _unstorable(x))), None)
    return None


def _pascal(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in name.split("_"))


OBSERVED_AT = "_observed"   # when each observed property was last recorded (ADR-0069 §3)
RESERVED_ID_PREFIXES = ("handoff:", "effect:", "drift:", "reservation:")   # the outbox's resolution streams (ADR-0024, ADR-0028); drift and reservations (ADR-0062)
UNKNOWN_ACTOR = fixed("Unknown actor.",
                      "call with credentials the identity file lists (`whoami` shows who you are)")
NO_TARGET = fixed("A target id is required.", "name the object to act on")


def no_action(action: str) -> str:
    return fixed(f"No action {action}.",
                 "use an action the declaration lists under `actions` (`--help` lists them)")


def _of_type(v: Any, t: str) -> bool:
    if t == "boolean":
        return isinstance(v, bool)
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "strings":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    return isinstance(v, str)


def origin_person(cmd: Command) -> dict[str, Any] | None:
    """The person a handoff acts on behalf of: the caller if a person, an agent's principal,
    or whoever a system actor itself acted for (docs/domain-schema.md, Handoffs)."""
    a = cmd.actor
    if a is not None and a.kind == "person":
        return a.ref()
    return cmd.on_behalf_of.ref() if cmd.on_behalf_of is not None else None


class Interpreter:
    def __init__(self, domain: Domain, clock: Callable[[], datetime] | None = None):
        self.d = domain
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._parsed: dict[str, Any] = {}
        # How a person takes a step an agent is refused, in this deployment (for the self domains,
        # the human request): added to such refusals' fix. None: the fix says only to ask a person.
        self.person_route: str | None = None
        # The harness plans a case on an instance that stands in for its example: `referrers()` then reads that one.
        self.own_first = False
        # Every object of a type, (id, state): set by the model, read by `referrers()` (ADR-0059).
        self.scan: Callable[[str], list[tuple[str, dict[str, Any]]]] | None = None
        # What a decision reads beyond its target, while `ReferenceModel.preview` asks: each
        # ("object", id) it looks at and each ("link", name) whose referrers it lists.
        self.reads: set[tuple[str, str]] | None = None
        # May (object type, property, actor, principal) be shown to that actor? Set by Execution
        # (ADR-0073 §3); None: everything is shown, as in the reference model and the harness.
        self.may_read: Callable[[str, str, Actor, Actor | None], bool] | None = None

    # -- helpers -------------------------------------------------------------------------
    def _expr(self, src: str):
        if src not in self._parsed:
            self._parsed[src] = parse(src)
        return self._parsed[src]

    def _target_values(self, check: str, env: Env, obj: str | None = None, actor: Actor | None = None,
                       principal: Actor | None = None) -> list[tuple[str, Any]]:
        """The value of each `target` path the check reads, in the order written; a path that does
        not evaluate (a missing link) is left out. A value the actor may not read is a `Hidden`
        naming who may (ADR-0073 §3)."""
        out: list[tuple[str, Any]] = []
        for p in sorted((p for p in paths_read(self._expr(check)) if p.root == "target" and p.attrs),
                        key=lambda p: check.find(p.dotted())):
            try:
                value = evaluate(p, env)
            except EvalError:
                continue
            if isinstance(value, (Linked, ObjectView)) and len(value):     # linked objects, not a value to show
                continue
            owner = self._owner(obj, p.attrs) if obj is not None else None
            if (owner is not None and actor is not None and self.may_read is not None
                    and not self.may_read(owner[0], owner[1], actor, principal)):
                value = refusals.Hidden(self._readers(*owner))
            out.append((p.dotted(), value))
        return out + self._sums(check, env, obj, actor, principal)

    def _sums(self, check: str, env: Env, obj: str | None, actor: Actor | None,
              principal: Actor | None) -> list[tuple[str, Any]]:
        """What each `sum()` of the check comes to, for one who may read all it adds (ADR-0077 §4)."""
        out: list[tuple[str, Any]] = []
        for n in dict.fromkeys(nodes(self._expr(check))):
            if not (isinstance(n, Call) and n.name == "sum"):
                continue
            if actor is not None and self.may_read is not None:
                read = fields_read(self.d, n, {"target": obj})        # what cannot be told is not shown
                if read is None or not all(self.may_read(t, p, actor, principal) for t, p in read):      # type: ignore[arg-type]
                    continue
            try:
                out.append((unparse(n), evaluate(n, env)))
            except EvalError:
                continue
        return out

    def _not_recorded(self, reason: str, check: str, env: Env, actor: Actor | None,
                      principal: Actor | None = None, layer: tuple[str, str] | None = None) -> str | None:
        """The refusal when a check failed because objects it ranges over are not recorded here
        (ADR-0077), else None. It names them only to one who may read both them and the object
        whose list names them."""
        try:
            evaluate(self._expr(check), env)
        except NotRecorded as e:
            shown = (actor is None or self.may_read is None
                     or all(self.may_read(t, None, actor, principal) for t in (e.obj, e.owner)))    # type: ignore[arg-type]
            return refusals.not_recorded(reason, e.obj, e.ids if shown else (), layer)
        except EvalError:
            pass
        return None

    def _owner(self, obj: str, attrs: Sequence[str]) -> tuple[str, str]:
        """The (object type, property) a target path ends on, following links from `obj`. A path
        that goes on past a property (into its value) ends on that property."""
        cur = obj
        for i, attr in enumerate(attrs):
            link = self.d.links.get(attr)
            if i < len(attrs) - 1 and link is not None and link.from_ == cur:
                cur = link.to
                continue
            return cur, attr
        return cur, attrs[-1]

    def _readers(self, obj: str, prop: str) -> tuple[str, ...] | None:
        """The roles the declaration lets read it, if it names them."""
        o = self.d.objects.get(obj)
        p = o.properties.get(prop) if o is not None else None
        roles = (p.read if p is not None else None) or (o.read if o is not None else None)
        return tuple(roles) if roles else None

    def _env(self, target: Any, actor: Actor | None, params: dict[str, Any], new: Any = None,
             principal: Actor | None = None) -> Env:
        """`actor.principal` is whom the actor answers for (ADR-0041, Resolved 4): an agent's
        principal, or the actor itself, so a rule can say "not the proposer, nor their agent"."""
        env = None
        if actor is not None:
            env = actor.as_env()
            who = principal if principal is not None and actor.kind == "agent" else actor
            env["principal"] = {k: v for k, v in who.as_env().items() if k in ("id", "kind", "roles", "role")}
        return Env({"target": target, "actor": env, "params": params, "new": new}, clock=self.clock,
                   functions={"referrers": self._referrers(new if new is not None else target)})

    def _referrers(self, subject: Any) -> Callable[..., list[Any]]:
        """`referrers('LINK')`: the objects whose LINK names `subject` (ADR-0059), and `referrers('LINK', OBJECT)`:
        those whose LINK names OBJECT (ADR-0077 §3). They are read as they are now; no isolation is promised,
        as for any linked object."""
        own = subject

        def referrers(link: Any, *other: Any) -> list[Any]:
            spec = self.d.links.get(link) if isinstance(link, str) else None
            if spec is None:
                raise EvalError(f"referrers(): no link {link!r}")
            if len(other) > 1:
                raise EvalError("referrers() takes a link's name and one object")
            subject = other[0] if other else own
            sid = subject.get("id") if isinstance(subject, Mapping) else None
            if other and (sid is None or getattr(subject, "_t", spec.to) != spec.to):
                raise EvalError(f"referrers('{link}', …): the {spec.to} it names is null, or not recorded here")
            if sid is None:
                return []
            if self.scan is None:
                raise EvalError("referrers() needs the store's objects, and none were given")
            lookup = getattr(subject, "_lookup", None) or (lambda oid: None)
            every = self.scan(spec.from_)
            if self.own_first and getattr(own, "_t", None) == spec.from_:
                every = [(oid, own._s if oid == own._s.get("id") else st) for oid, st in every]
            found = [(oid, st) for oid, st in every
                     if st.get(link) == sid or (isinstance(st.get(link), list) and sid in st[link])]
            if self.reads is not None:
                self.reads |= {("link", link), *(("object", oid) for oid, _ in found)}
            return [ObjectView(self.d, spec.from_, st, lookup) for _, st in found]
        return referrers

    @staticmethod
    def _permissions(cmd: Command) -> dict[str, Any] | None:
        """The permissions in force when the command ran: the actor's roles, the principal's,
        and the grant's scope. Toprope does not issue them (the Identity port does, ADR-0016), so
        it records them with what they allowed; a changed role or a new grant shows as a
        difference between events (ADR-0041, Resolved 5)."""
        if cmd.actor is None:
            return None
        out: dict[str, Any] = {"roles": list(cmd.actor.roles)}
        if cmd.on_behalf_of is not None:
            out["principal_roles"] = list(cmd.on_behalf_of.roles)
        if cmd.grant is not None:
            g = cmd.grant
            out["grant"] = {"id": g.id, "actions": sorted(g.actions),
                            "targets": sorted(g.targets) if g.targets is not None else None,
                            "expires_at": g.expires_at.isoformat() if g.expires_at else None}
        return out

    @staticmethod
    def _principal(cmd: Command) -> Actor | None:
        return cmd.on_behalf_of if cmd.actor.kind == "agent" else None

    def _rule_ok(self, rule: str | ActorRule, actor: Actor, view: Any, params: dict) -> bool:
        role = rule.role if isinstance(rule, ActorRule) else rule
        if role not in actor.roles:
            return False
        if isinstance(rule, ActorRule) and rule.where:
            try:
                return evaluate(self._expr(rule.where), self._env(view, actor, params)) is True
            except EvalError:
                return False
        return True

    def actor_allowed(self, action: Action, cmd: Command, view: Any) -> tuple[bool, str]:
        """Step 4: role or relation, grant, `requires: human`. Agents need both their own rule
        and their principal's rule to pass, plus a grant covering the action (ADR-0016).
        The principal must be a person (ADR-0021)."""
        a = cmd.actor
        assert a is not None
        if action.requires == "human" and a.kind != "person":
            return False, refusals.by_person(cmd.action, self.person_route)
        if not any(self._rule_ok(r, a, view, cmd.params) for r in action.actor):
            return False, refusals.not_allowed(a.id, cmd.action, action.actor, a.kind, self.person_route)
        if a.kind == "agent":
            p, g = cmd.on_behalf_of, cmd.grant
            if p is None or g is None:
                return False, fixed("An agent needs a principal and a grant.",
                                    "give the agent the person it works for and a grant (an `agents` entry "
                                    "of the identity file)")
            if p.kind != "person":
                return False, fixed("An agent acts only on behalf of a person.",
                                    "make the agent's principal a person in the identity file")
            if cmd.action not in g.actions or (g.targets is not None and cmd.target not in g.targets):
                return False, fixed(f"Grant {g.id} does not cover {cmd.action} on {cmd.target}.",
                                    "ask the person the agent works for to widen the grant, or to take it "
                                    "themselves" + (f": {self.person_route}" if self.person_route
                                                                         else ""))
            if g.expires_at is not None and (cmd.at or self.clock()) >= g.expires_at:
                return False, fixed(f"Grant {g.id} has expired.",
                                    "ask the person the agent works for to renew the grant in the identity file")
            if not any(self._rule_ok(r, p, view, cmd.params) for r in action.actor):
                return False, refusals.principal_not_allowed(p.id, cmd.action, action.actor, self.person_route)
        return True, ""

    def cell(self, obj_type: str, state: str, action: str, actors: list[Actor]) -> str | Deny:
        """Step 5: resolve the matrix cell. Missing cell or row → undecided.

        A `by_role` cell is resolved for every given actor (an agent and its principal) and every
        role each holds that the cell lists (roles it does not list are n/a). The cell allows
        only if all of them allow the same target state; otherwise the most restrictive outcome
        wins: deny, then n/a, then undecided (ADR-0021). The result never depends on role order.
        """
        return refusals.resolve(self.d, obj_type, state, action, [a.roles for a in actors])

    # -- the decision ----------------------------------------------------------------------
    def decide(self, cmd: Command, state: dict[str, Any] | None, lookup: Lookup,
               approvals: Sequence[Event] = ()) -> Decision:
        """`approvals`: the object's approval events since its last change (ADR-0066 §2)."""
        d, at = self.d, cmd.at or self.clock()
        if cmd.actor is None:
            return Decision(Outcome("rejected", "unauthenticated", UNKNOWN_ACTOR), (), ())
        action = d.actions.get(cmd.action)
        if action is None:
            return Decision(Outcome("rejected", "unknown-action", no_action(cmd.action)), (), ())
        obj = action.object_type
        creating = action.creates is not None
        bad = self.invalid_params(action, cmd.params)                       # ADR-0021: input check
        if cmd.target is not None and cmd.target.startswith(RESERVED_ID_PREFIXES):
            bad = fixed(f"Object ids may not start with {' or '.join(RESERVED_ID_PREFIXES)} (outbox records).",
                        "choose an id without that prefix")
        if cmd.target is None or bad:
            why = NO_TARGET if cmd.target is None else bad
            return Decision(Outcome("rejected", "invalid-command", why), (), ())
        if (creating and state is not None) or (not creating and state is None):
            # Existence is only revealed to actors whose role could act at all (ADR-0021).
            roles = {r.role if isinstance(r, ActorRule) else r for r in action.actor}
            principal = cmd.on_behalf_of if cmd.actor.kind == "agent" else None
            if not roles & set(cmd.actor.roles) or (principal is not None and not roles & set(principal.roles)):
                return self._attempt(cmd, obj, "actor", refusals.not_allowed(
                    cmd.actor.id, cmd.action, action.actor, cmd.actor.kind, self.person_route), state)
            code, why = (("exists", fixed(f"{cmd.target} already exists.", "choose a new id, or act on the "
                                          "existing object with an action that does not create one")) if creating
                         else ("not-found", fixed(f"No {obj} {cmd.target}.", f"check the id, or create the {obj} "
                                                  "first")))
            return Decision(Outcome("rejected", code, why), (), ())

        meta = dict(at=at, actor=cmd.actor.ref(), domain_version=d.version,
                    on_behalf_of=cmd.on_behalf_of.ref() if cmd.on_behalf_of else None,
                    grant=cmd.grant.id if cmd.grant else None, thread_id=cmd.thread_id, run_id=cmd.run_id,
                    causation=cmd.causation, permissions=self._permissions(cmd))
        stream = cmd.target or ""

        def deny(code: str, reason: str) -> Decision:
            return self._attempt(cmd, obj, code, reason, state)

        current = state or {}
        view = ObjectView(d, obj, current, lookup)

        ok, why = self.actor_allowed(action, cmd, view)                                   # step 4
        if not ok:
            return deny("actor", why)

        tr = d.transitions.get(obj)
        if creating:                                                                        # no source state
            next_state = tr.initial if tr else None
        elif tr is not None:                                                                # step 5
            who = [cmd.actor] + ([cmd.on_behalf_of] if cmd.actor.kind == "agent" and cmd.on_behalf_of else [])
            frm_ = current.get(tr.field)
            c = self.cell(obj, frm_, cmd.action, who)
            held = [a.roles for a in who]
            if c == "n/a":
                return deny("not-applicable", refusals.not_applicable(d, obj, frm_, cmd.action, held))
            if c == "undecided":
                return deny("undecided", refusals.undecided(obj, frm_, cmd.action))
            if isinstance(c, Deny):
                return deny("matrix", refusals.matrix_denied(d, obj, frm_, cmd.action, c.deny, held))
            next_state = c
        else:
            next_state = None

        from ..decl.rules import covering, meets  # step 5b (ADR-0048)
        frm = None if creating or tr is None else current.get(tr.field)
        principal = cmd.on_behalf_of if cmd.actor.kind == "agent" else None
        def rule_check(src: str) -> bool:                                                    # fail closed
            try:
                return evaluate(self._expr(src), self._env(view, cmd.actor, cmd.params, principal=principal)) is True
            except EvalError:
                return False
        stale = self._stale(obj, current, self._reads(action, covering(d, cmd.action, frm)), at)  # ADR-0069 §3
        if stale is not None:
            return deny("stale", stale)
        for rid, rule in covering(d, cmd.action, frm):
            if not meets(rule, cmd.actor.kind, cmd.actor.roles, principal.roles if principal else None, rule_check):
                src = getattr(rule.requires, "check", None)
                gap = None if src is None else self._not_recorded(
                    rule.reason, src, self._env(view, cmd.actor, cmd.params, principal=principal), cmd.actor, principal,
                    _layer_of(rule, rid))
                return deny(rid, gap or refusals.rule_unmet(rule.reason, rule.requires, cmd.actor.kind, self.person_route,
                                                     _layer_of(rule, rid), d))

        for pre in action.preconditions:                                                    # step 6
            try:
                passed = evaluate(self._expr(pre.check), self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd))) is True
            except NotRecorded:
                env = self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd))
                return deny(pre.id, self._not_recorded(pre.reason, pre.check, env, cmd.actor, self._principal(cmd),
                                                       _layer_of(pre, pre.id)) or pre.reason)
            except EvalError as e:
                return deny(pre.id, fixed(f"{pre.reason} (could not evaluate: {e})",
                                          "give the params the check reads, or fix the check in the declaration"))
            if not passed:
                now = self._target_values(pre.check, self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd)),
                                          obj, cmd.actor, self._principal(cmd))
                return deny(pre.id, refusals.precondition(pre.reason, pre.check, d, _layer_of(pre, pre.id), now,
                                                           cmd.action, (obj, frm) if tr is not None else None))

        new = copy.deepcopy(current)                                                        # step 9
        changes: dict[str, Any] = {}
        if creating:
            # Only declared params that name a property or an outgoing link; never the state field.
            fields = set(d.objects[obj].properties) | {n for n, l in d.links.items() if l.from_ == obj}
            fields.discard(tr.field if tr else None)
            new = {"id": cmd.target, **{k: copy.deepcopy(v) for k, v in cmd.params.items()
                                        if k in action.params and k in fields}}
            changes.update(new)
        if tr is not None and next_state is not None:
            new[tr.field] = changes[tr.field] = next_state
        for eff in action.effects:
            if eff.call is not None:      # a kernel-service call: emitted after the append (step 12)
                continue
            if eff.create is not None:
                # Creating another object from an effect is not supported yet: fail closed.
                return Decision(Outcome("rejected", "unsupported-effect",
                                        fixed(f"create effects are not supported ({eff.create})",
                                              "create the object with its own create action instead"), state), (), ())
            for key, value in (eff.set or {}).items():
                if key.startswith("new.") and not creating:
                    return Decision(Outcome("rejected", "unsupported-effect",
                                            fixed(f"{key}: `new.` is only valid in a create action",
                                                  "set `target.` fields in this action"), state), (), ())
                attr = key.split(".", 1)[1] if key.startswith(("target.", "new.")) else key
                if isinstance(value, str):
                    try:
                        value = evaluate(self._expr(value), self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd)))
                    except EvalError as e:
                        gap = self._not_recorded(f"{key} cannot be set.", value, self._env(
                            view, cmd.actor, cmd.params, principal=self._principal(cmd)), cmd.actor, self._principal(cmd))
                        if gap is not None:
                            return Decision(Outcome("rejected", "effect-error", gap, state), (), ())
                        return Decision(Outcome("rejected", "effect-error", fixed(
                            f"{key}: {e}", "give the params the effect reads, or fix its expression in the "
                            "declaration"), state), (), ())
                if isinstance(value, datetime):
                    value = value.isoformat()
                new[attr] = changes[attr] = value

        seen = self._observing(cmd.action, obj, action, current, at)                        # ADR-0069 §3
        if seen is not None:
            new[OBSERVED_AT] = changes[OBSERVED_AT] = seen
        for inv in self.violated_invariants(obj, new, lookup, cmd.actor, cmd.params):        # step 10
            ev = Event("InvariantGuardTriggered", stream, obj, kind="attempt",
                       payload={"action": cmd.action, "invariant": inv.id, "reason": inv.reason}, **meta)
            gap = self._not_recorded(inv.reason, inv.check, self._env(ObjectView(d, obj, new, lookup), cmd.actor, cmd.params),
                                     cmd.actor, self._principal(cmd), _layer_of(inv, inv.id))
            return Decision(Outcome("rejected", "invariant-guard", gap or refusals.invariant(inv.reason, inv.check, d,
                                                                                _layer_of(inv, inv.id)), state),
                            (), (ev,))

        approved_by: list[dict[str, Any]] = []
        if action.approvals is not None:                                                    # step 7
            got = self._approve(cmd, action, approvals, at)
            if isinstance(got, Decision):
                return got
            if isinstance(got, str):
                return deny("approvals", got)
            approved_by = got

        etype = action.event or (f"{obj}Created" if creating else f"{obj}{_pascal(cmd.action)}")
        # Events own deep copies, so no caller can mutate history (replay parity).
        events = [Event(etype, stream, obj, payload=copy.deepcopy(
            {"changes": changes, "params": cmd.params, "action": cmd.action, "created": creating,
             **({"approved_by": approved_by} if approved_by else {})}), **meta)]
        if action.records_decision:
            events.append(Event("DecisionRecorded", stream, obj, kind="decision", payload=copy.deepcopy(
                {"action": cmd.action, "params": cmd.params, "inputs": current,
                 **({"rationale": cmd.params["rationale"]} if cmd.params.get("rationale") else {})}),
                **meta))
        events += self._handoffs(cmd, obj, new, lookup, meta)                              # step 12
        events += self._calls(cmd, action, obj, new, lookup, meta)
        return Decision(Outcome("ok", state=copy.deepcopy(new)), tuple(events), ())

    def _approve(self, cmd: Command, action: Action, prior: Sequence[Event],
                 at: datetime) -> Decision | str | list[dict[str, Any]]:
        """Step 7 (ADR-0015, ADR-0066 §2). The caller has passed every other check. Their approval
        counts for `from_role` if they hold it, and for the first role of `from_each` they hold that
        no one has approved yet. A person approves once: an agent's approval is its principal's.
        Approvals for other params, or older than `within`, do not count. Returns the refusal's
        reason, the `pending` decision that records this approval, or, when this one completes
        them, every approval that counted (the caller's last)."""
        spec = action.approvals
        assert spec is not None
        person = cmd.on_behalf_of if cmd.actor.kind == "agent" and cmd.on_behalf_of else cmd.actor
        roles = set(cmd.actor.roles) & set(person.roles) if person is not cmd.actor else set(cmd.actor.roles)
        live = [e.payload for e in prior if e.kind == "approval" and e.payload.get("action") == cmd.action
                and e.payload.get("params") == cmd.params
                and (spec.within is None or e.at is None or (at - e.at).total_seconds() <= spec.within.seconds())]
        if any(p["person"] == person.id for p in live):
            return fixed(f"{person.id} already approved {cmd.action} here; one person approves once. "
                         f"Still needed: {self._missing(spec, live)}.",
                         "ask another person who holds a role still needed")
        counted = [r for p in live for r in p["counts"]]
        mine = []
        if spec.from_role in roles and counted.count(spec.from_role) < (spec.count or 0):
            mine.append(spec.from_role)
        each = next((r for r in spec.from_each or [] if r in roles and r not in counted), None)
        if each is not None and each not in mine:
            mine.append(each)
        if not mine:                       # it would advance nothing still needed
            return fixed(f"{person.id}'s approval would not count for {cmd.action}: it needs "
                         f"{self._missing(spec, live)}.", "ask a person who holds a role still needed")
        mine_rec = {"person": person.id, "counts": mine, "at": at.isoformat()}
        after = live + [mine_rec]
        if not self._missing(spec, after):
            return [{"person": p["person"], "counts": p["counts"]} for p in after]
        ev = Event("ApprovalRecorded", cmd.target or "", action.object_type, kind="approval", at=at,
                   actor=cmd.actor.ref(), domain_version=self.d.version,
                   on_behalf_of=cmd.on_behalf_of.ref() if cmd.on_behalf_of else None,
                   grant=cmd.grant.id if cmd.grant else None, thread_id=cmd.thread_id, run_id=cmd.run_id,
                   permissions=self._permissions(cmd),
                   payload=copy.deepcopy({"action": cmd.action, "params": cmd.params, "person": person.id,
                                          "counts": mine}))
        return Decision(Outcome("pending", "approvals", fixed(
            f"Approval of {cmd.action} recorded for {person.id}. Still needed: {self._missing(spec, after)}.",
            "ask those people to take the same action with the same params; any change to "
            f"{cmd.target} first resets the approvals"), None), (ev,), ())

    @staticmethod
    def _missing(spec: Any, live: list[dict[str, Any]]) -> str:
        """What the approvals still need, in words; empty when they are met."""
        counted = [r for p in live for r in p["counts"]]
        out = []
        if spec.count is not None and counted.count(spec.from_role) < spec.count:
            n = spec.count - counted.count(spec.from_role)
            out.append(f"{n} more {'person' if n == 1 else 'people'} with role {spec.from_role}")
        out += [f"one person with role {r}" for r in spec.from_each or [] if r not in counted]
        return ", ".join(out)

    def _calls(self, cmd: Command, action: Action, obj: str, new: dict[str, Any], lookup: Lookup,
               meta: dict[str, Any]) -> list[Event]:
        """Kernel-service calls (ADR-0028), as outbox entries appended with the action. Inputs
        are evaluated on the resulting state; one that cannot be evaluated is recorded with its
        error, and the service then replies with a failure."""
        out = []
        view = ObjectView(self.d, obj, new, lookup)
        for k, eff in enumerate(action.effects):
            if eff.call is None:
                continue
            payload: dict[str, Any] = {"service": eff.call, "reply": eff.reply, "index": k, "inputs": {}, "error": None}
            try:
                env = self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd))
                payload["inputs"] = {i: evaluate(self._expr(src), env) for i, src in eff.with_.items()}
                svc = kernel_service(eff.call)
                for i, v in payload["inputs"].items():
                    want = svc.inputs.get(i) if svc else None
                    if v is None and svc and i in svc.optional:
                        continue
                    if want and not _of_type(v, want):
                        raise EvalError(f"input '{i}' must be a {want}, got {v!r}")
            except EvalError as e:
                payload["error"] = str(e)
            out.append(Event("EffectRequested", cmd.target or "", obj, kind="outbox",
                             payload=copy.deepcopy(payload), **meta))
        return out

    def _handoffs(self, cmd: Command, obj: str, new: dict[str, Any], lookup: Lookup,
                  meta: dict[str, Any]) -> list[Event]:
        """Outbox entries, appended atomically with the sender's events and sent after the
        append (step 12). A mapping that cannot be evaluated is recorded with its error and
        never blocks the sender's action."""
        out = []
        view = ObjectView(self.d, obj, new, lookup)
        origin = origin_person(cmd)
        for name, h in self.d.handoffs.items():
            if h.when.action != cmd.action:
                continue
            payload: dict[str, Any] = {"handoff": name, "to": h.to.model_dump(), "origin": origin,
                                       "target": None, "params": {}, "error": None}
            try:
                env = self._env(view, cmd.actor, cmd.params, principal=self._principal(cmd))
                target = evaluate(self._expr(h.target), env)
                if not isinstance(target, str) or not target:
                    raise EvalError(f"target must be a non-empty string, got {target!r}")
                params = {k: evaluate(self._expr(src), env) for k, src in h.params.items()}
                payload.update(target=target, params=params)
            except EvalError as e:
                payload["error"] = str(e)
            out.append(Event("HandoffRequested", cmd.target or "", obj, kind="outbox",
                             payload=copy.deepcopy(payload), **meta))
        return out

    def violated_invariants(self, obj_type: str, state: Mapping[str, Any], lookup: Lookup,
                            actor: Actor | None = None, params: dict[str, Any] | None = None,
                            scope: str = "aggregate") -> list[Invariant]:
        """The invariants of `scope` on `obj_type` that `state` breaks, in declaration order. An
        invariant that cannot be evaluated counts as broken (fail closed). The gate guards only the
        aggregate ones; the harness and TLC check the cross ones (ADR-0060 §1)."""
        view = ObjectView(self.d, obj_type, state, lookup)
        out = []
        for inv in self.d.invariants:
            if inv.on != obj_type or inv.scope != scope:
                continue
            try:
                holds = evaluate(self._expr(inv.check), self._env(view, actor, params or {})) is True
            except EvalError:
                holds = False
            if not holds:
                out.append(inv)
        return out

    def _attempt(self, cmd: Command, obj: str, code: str, reason: str, state: Any) -> Decision:
        a = cmd.actor
        ev = Event("DeniedAttempt", cmd.target or "", obj, kind="attempt", at=cmd.at or self.clock(),
                   actor=a.ref() if a else None, domain_version=self.d.version,
                   on_behalf_of=cmd.on_behalf_of.ref() if cmd.on_behalf_of else None,
                   grant=cmd.grant.id if cmd.grant else None, thread_id=cmd.thread_id, run_id=cmd.run_id,
                   permissions=self._permissions(cmd),
                   payload=copy.deepcopy({"action": cmd.action, "code": code, "reason": reason, "params": cmd.params}))
        return Decision(Outcome("denied", code, reason, copy.deepcopy(state)), (), (ev,))

    @staticmethod
    def invalid_params(action: Action, params: dict[str, Any]) -> str | None:
        """Shape-check params against the declaration (ADR-0021). None if valid."""
        py = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "datetime": str}
        for name in params:
            if name not in action.params:
                return fixed(f"Unknown param '{name}'.",
                             f"leave it out; the action takes {sorted(action.params) or 'no params'}")
        for name, spec in action.params.items():
            if name not in params or params[name] is None:
                if not spec.optional:
                    return fixed(f"Missing param '{name}'.", f"give the param '{name}' a value")
                continue
            vals = params[name] if spec.many else [params[name]]
            if spec.many and not isinstance(params[name], list):
                return fixed(f"Param '{name}' must be a list.", "give a list, even of one value")
            for v in vals:
                if (why := _unstorable(v)) is not None:
                    return fixed(f"Param '{name}' {why}.", "give a value that can be stored")
                if spec.enum is not None and v not in spec.enum:
                    return fixed(f"Param '{name}' must be one of {spec.enum}.", "give one of those values")
                if spec.type is not None and (not isinstance(v, py[spec.type]) or
                                              (spec.type in ("integer", "number") and isinstance(v, bool))):
                    return fixed(f"Param '{name}' must be a {spec.type}.", f"give a value of type {spec.type}")
                if spec.ref is not None and not isinstance(v, str):
                    return fixed(f"Param '{name}' must be an id of {spec.ref}.",
                                 f"give the id of a {spec.ref}, as text")
        return None

    def _reads(self, action: Any, rules: Any) -> list[str]:
        """The checks of an action's preconditions and of the `check` rules that cover it."""
        out = [pre.check for pre in action.preconditions]
        out += [r.requires.check for _, r in rules if getattr(r.requires, "check", None) is not None]
        return out

    def _stale(self, obj: str, current: dict[str, Any], checks: list[str], at: datetime) -> str | None:
        """The refusal when a check reads an observed property recorded too long ago, or never
        (ADR-0069 §3), else None."""
        props = self.d.objects[obj].properties
        observed = {k: p.observed for k, p in props.items() if p.observed is not None}
        if not observed:
            return None
        read: set[str] = set()
        for c in checks:
            try:
                read |= {x.attrs[0] for x in paths_read(self._expr(c)) if x.root == "target" and x.attrs}
            except Exception:                                   # an unparsable check is refused by its own step
                continue
        stamps = current.get(OBSERVED_AT) or {}
        for name in sorted(read & set(observed)):
            o = observed[name]
            ts = stamps.get(name)
            if ts is None:
                return refusals.stale(obj, name, o.by, None)
            age = (at - datetime.fromisoformat(ts)).total_seconds()
            if age > o.fresh_for.seconds():
                return refusals.stale(obj, name, o.by, age)
        return None

    def _observing(self, name: str, obj: str, action: Any, current: dict[str, Any], at: datetime) -> dict[str, str] | None:
        """When this action is the one that records observed properties, their new read times."""
        props = self.d.objects[obj].properties
        sets = {k.split(".", 1)[1] for e in action.effects for k in (e.set or {}) if k.startswith("target.")}
        mine = [k for k, p in props.items() if p.observed is not None and p.observed.by == name and k in sets]
        if not mine:
            return None
        return {**(current.get(OBSERVED_AT) or {}), **{k: at.isoformat() for k in mine}}

    def allowed_actions(self, obj_type: str, state: dict[str, Any], actor: Actor, lookup: Lookup,
                        on_behalf_of: Actor | None = None, grant: Grant | None = None) -> list[str]:
        """Actions this actor could take now: steps 4-6, where preconditions that read
        `params` are skipped (they depend on the input and are checked at call time). An action
        listed here can succeed with valid params; one not listed cannot succeed with any.
        An agent is checked with its principal and grant, exactly as in `decide`."""
        return [n for n, why in self.action_options(obj_type, state, actor, lookup, on_behalf_of, grant).items()
                if why is None]

    def action_options(self, obj_type: str, state: dict[str, Any], actor: Actor, lookup: Lookup,
                       on_behalf_of: Actor | None = None,
                       grant: Grant | None = None) -> dict[str, tuple[str, str] | None]:
        """Each action on this object type, and why this actor cannot take it now: None when it
        can (as `allowed_actions` lists it), else (code, reason) worded as `decide` words that
        refusal. Preconditions that read `params` are left to the call."""
        out: dict[str, tuple[str, str] | None] = {}
        who = [actor] + ([on_behalf_of] if actor.kind == "agent" and on_behalf_of else [])
        view = ObjectView(self.d, obj_type, state, lookup)
        tr = self.d.transitions.get(obj_type)
        frm = state.get(tr.field) if tr else None
        from ..decl.rules import covering, meets
        for name, a in self.d.actions.items():
            if a.target != obj_type:
                continue
            cmd = Command(actor, name, state.get("id"), {}, at=self.clock(), on_behalf_of=on_behalf_of, grant=grant)
            ok, why = self.actor_allowed(a, cmd, view)
            if not ok:
                out[name] = ("actor", why)
                continue
            if tr is not None:
                c = self.cell(obj_type, frm, name, who)
                held = [w.roles for w in who]
                if c == "n/a":
                    out[name] = ("not-applicable", refusals.not_applicable(self.d, obj_type, frm, name, held))
                    continue
                if c == "undecided":
                    out[name] = ("undecided", refusals.undecided(obj_type, frm, name))
                    continue
                if isinstance(c, Deny):
                    out[name] = ("matrix", refusals.matrix_denied(self.d, obj_type, frm, name, c.deny, held))
                    continue

            def rule_check(src: str) -> bool:      # a check that reads params is decided on submit
                if any(p.root == "params" for p in paths_read(self._expr(src))):
                    return True
                try:
                    return evaluate(self._expr(src), self._env(view, actor, {}, principal=on_behalf_of)) is True
                except EvalError:
                    return False
            unmet = next(((rid, r) for rid, r in covering(self.d, name, frm if tr else None)
                          if not meets(r, actor.kind, actor.roles, on_behalf_of.roles if on_behalf_of else None,
                                       rule_check)), None)
            if unmet is not None:
                rid, r = unmet
                src = getattr(r.requires, "check", None)
                gap = None if src is None else self._not_recorded(
                    r.reason, src, self._env(view, actor, {}, principal=on_behalf_of), actor, on_behalf_of, _layer_of(r, rid))
                out[name] = (rid, gap or refusals.rule_unmet(r.reason, r.requires, actor.kind, self.person_route,
                                                      _layer_of(r, rid), self.d))
                continue
            out[name] = None
            stale = self._stale(obj_type, state, self._reads(a, covering(self.d, name, frm if tr else None)),
                                self.clock())
            if stale is not None:
                out[name] = ("stale", stale)
                continue
            for pre in a.preconditions:
                if any(p.root == "params" for p in paths_read(self._expr(pre.check))):
                    continue
                env = self._env(view, actor, {}, principal=on_behalf_of)
                try:
                    passed = evaluate(self._expr(pre.check), env) is True
                except EvalError:
                    passed = False
                if not passed:
                    gap = self._not_recorded(pre.reason, pre.check, env, actor, on_behalf_of, _layer_of(pre, pre.id))
                    out[name] = (pre.id, gap or refusals.precondition(pre.reason, pre.check, self.d, _layer_of(pre, pre.id),
                                                               self._target_values(pre.check, env, obj_type, actor,
                                                                                   on_behalf_of), name,
                                                               (obj_type, frm) if tr else None))
                    break
        return out


def guarded_by(d: Domain, reason: str | None) -> str | None:
    """The id of the invariant whose guard gave this reason, a policy's too, or one that could not be told."""
    for i in d.invariants:
        layer = _layer_of(i, i.id)
        named = f"{i.reason} [policy:{layer[0]}/{layer[1]}]" if layer else i.reason
        if reason == refusals.invariant(i.reason, i.check, d, layer) or (reason or "").startswith(f"{named} It cannot be told"):
            return i.id
    return None


def _layer_of(el: Any, rid: str) -> tuple[str, str] | None:
    """(policy, id) for an element a policy added (ADR-0069), else None."""
    src = getattr(el, "source", None)
    return (src.ref, rid) if src is not None and src.kind == "policy" and src.ref else None
