"""Execution: the runtime entry point for commands (docs/semantics.md §2, ADR-0012, ADR-0016).

It resolves the caller through the Identity port (step 1) and runs the same steps as the
reference model on a durable event store. Surfaces (MCP, HTTP, UI) call `submit`, never the
store or the interpreter directly, so every action goes through one gate.
"""

from __future__ import annotations

import copy
import dataclasses
from contextlib import contextmanager
from types import SimpleNamespace

from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from typing import Any

from ..decl.models import Domain
from ..errors import fixed
from ..identity import Caller, Identity
from ..semantics.interpreter import NO_TARGET, no_action
from ..semantics.model import ReferenceModel
from ..types import Actor, Command, Event, Outcome
from ..store import EventStore
from ..visibility import MayRead, declared, hidden, visible, visible_events


class Execution:
    def __init__(self, domain: Domain, store: EventStore, identity: Identity,
                 clock: Callable[[], datetime] | None = None, transport: Any = None,
                 accepts: dict[str, set[str]] | None = None, services: Any = None):
        """`transport` (a HandoffTransport) sends this domain's handoffs after each append.
        `accepts` (from a composition, ADR-0026) maps each receiving action to the handoffs
        wired to it (`<sender domain>.<handoff>`); any other handoff is refused. None: a domain
        served alone accepts any handoff its actor rules allow."""
        self.d = domain
        self.store = store
        self.identity = identity
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.transport = transport
        self.accepts = accepts
        self.services = services          # KernelServices: runs this domain's kernel calls (ADR-0028)
        self.gate: Any = None             # `toprope.proxy.locks.Gate`: the locks this call holds; None: nobody shares the store
        self.wait = 0.0                   # seconds a command waits for an object another call holds
        self.parallel = False             # upstream calls may go beside each other (the binding's `parallel: true`)
        self.for_call: Callable[[Any], Execution] | None = None    # `beside`, over the upstream: set by `toprope.proxy.guard`
        self._frames = 0
        self._dispatching = False
        self._later: list[tuple[int, Event]] = []   # upstream calls set off during a dispatch, and at what depth
        self._reaction_depth = 0
        self._noted: list[tuple[str, str, str]] = []   # reactions held behind a call since the last command ended: (reaction, source, key)
        self.leave_unsent = False         # upstream calls are left for the next `--resolve`, which has the server open
        self._stale: set[str] = set()     # calls asked for again whose object moved on: not sent
        self._mine: set[str] = set()      # the upstream calls this command set off: sent in their turn
        # Asked before a command whose action calls an upstream tool (ADR-0074 §2), whoever takes it:
        # (action, target, actor) -> why it may not be sent, or None. `toprope.proxy.guard` sets it
        # to read the object from the server and to stop at drift.
        self.before_call: Callable[[str, str, Actor], Outcome | None] | None = None
        # Asked after it, on what it read: why the call may still not be made (ADR-0077 §3).
        self.after_read: Callable[[Command], Outcome | None] | None = None
        # What `before_call` just read, by (object, read tool), for the one call it was read for.
        self.readings: dict[tuple[str, str], Any] = {}
        # Asked just before an upstream call is sent, with those readings: (entry, readings) ->
        # (what to keep of the object as it is before the call, why it may not be sent or None).
        self.before_send: Callable[[Any, dict[tuple[str, str], Any]], tuple[Any, str | None]] | None = None
        # Called when a call's answer was lost, or a screen's run ended (ADR-0074 §3): (outbox, entry) -> settles it if a read-back can.
        self.read_back: Callable[[Any, Any], None] | None = None
        # Reads open calls back again: of one object, or None for all.
        self.look_again: Callable[[str | None], dict[str, Any] | None] | None = None
        self.looked: list[dict[str, Any]] = []     # what those looks settled since the held reactions were last taken
        self._settling: set[str] = set()  # effects whose reply is being applied now
        self._model = ReferenceModel(domain, store, clock=self.clock, seed_world=False)
        # Who may read what (ADR-0073). Stage 1: the declaration cannot say `read` yet, so this
        # lets everyone read everything; tests replace it to hide a property.
        self.may_read: MayRead = declared(domain)
        self._model.interp.may_read = self._actor_may_read     # what a refusal may show (§3)

    @property
    def person_route(self) -> str | None:
        """How a person takes a step an agent is refused, in this deployment: added to such
        refusals' fix. Set by the adapter from its configuration; None says only to ask a person."""
        return self._model.interp.person_route

    @person_route.setter
    def person_route(self, route: str | None) -> None:
        self._model.interp.person_route = route or None

    # -- commands ----------------------------------------------------------------------------
    def submit(self, credentials: str | None, action: str, target: str | None,
               params: dict[str, Any] | None = None, idempotency_key: str | None = None,
               thread_id: str | None = None, run_id: str | None = None) -> Outcome:
        # Step 0 (command validation) before step 1 (identity), as in docs/semantics.md.
        spec = self.d.actions.get(action)
        if spec is None:
            return Outcome("rejected", "unknown-action", no_action(action))
        if target is None:
            return Outcome("rejected", "invalid-command", NO_TARGET)
        if not idempotency_key:
            # Every command from outside the process carries a key (docs/semantics.md §1).
            return Outcome("rejected", "invalid-command", fixed("An idempotency key is required.",
                                                                "give each command a key of its own, and the same "
                                                                "key when you send it again"))
        bad = self._model.interp.invalid_params(spec, dict(params or {}))
        if bad:
            return Outcome("rejected", "invalid-command", bad)
        caller = self.identity.resolve(credentials)
        if caller is None:
            return Outcome("rejected", "unauthenticated", fixed("Unknown or missing credentials.",
                                                                "give a token or git identity the identity file lists"))
        cmd = Command(caller.actor, action, target, dict(params or {}), idempotency_key, self.clock(),
                      caller.on_behalf_of, caller.grant, thread_id, run_id)
        return self._as_seen(self._command(cmd, self.wait), target, caller)

    def beside(self, gate: Any) -> Execution:
        """A copy for one call that goes beside others: what is known during a call is its own."""
        one = copy.copy(self)
        one.gate, one._frames, one.leave_unsent = gate, 0, False
        one._dispatching, one._later, one._reaction_depth, one._noted = False, [], 0, []
        one._mine, one._stale, one._settling, one.readings = set(), set(), set(), {}
        return one

    @contextmanager
    def frame(self) -> Iterator[None]:
        """The objects held in it are let go when the outermost one ends."""
        self._frames += 1
        try:
            yield
        finally:
            self._frames -= 1
            if not self._frames:
                self._let_go()

    def _let_go(self) -> None:
        if self.gate is not None and self._frames <= 1:
            self.gate.let_go()

    def hold(self, oid: str, wait: float = 0) -> bool:
        """Hold an object until the outermost `frame` ends; False when another call holds it."""
        return self.gate is None or self.gate.hold(oid, wait)

    def _command(self, cmd: Command, wait: float = 0) -> Outcome:
        """Run a command to the end of the calls it makes, holding its object. One that calls nothing
        needs it too, but only until it is recorded: a call's object may not move to another stage while
        the server works on it, and others may need this one while the server works on something else."""
        with self.frame():
            before = self.gate is not None and bool(cmd.target) and self.gate.holds(cmd.target)
            if cmd.target and not self.hold(cmd.target, wait):
                return Outcome("denied", "still-running", fixed(
                    f"Refused: another call on {cmd.target} is still running",
                    "ask again in a moment, with the same key; nothing is sent twice"), held=True)
            if self.gate is not None:
                cmd = dataclasses.replace(cmd, at=self.clock())      # it may have waited
            out = self._execute(cmd)
            if self.gate is not None and cmd.target and not before and not self._calls_upstream(cmd.action):
                self.gate.let_go(cmd.target)
            return self._after(out)

    def _execute(self, cmd: Command) -> Outcome:
        """Run a command, unless its action calls an upstream tool that may not be called now."""
        if not (self._dispatching or self._settling or self._reaction_depth):
            self._mine = set()                 # what an earlier look or settling set off is not this command's
        alone = self.gate is not None and bool(cmd.target) and self.gate.holds(cmd.target)
        calls = self._calls_upstream(cmd.action)
        before = calls and self.store.claimed((cmd.actor.id, cmd.action, cmd.target, cmd.idempotency_key))
        out = self._model.execute(cmd, self._held if calls else None, alone=alone)
        if before and out.ok:
            self._unsent_before(out)
        if not out.ok:
            self.readings = {}                 # read for a call that is not made
        return out

    def _unsent_before(self, out: Outcome) -> None:
        """A command decided before, whose upstream call was not sent: its process stopped. It is sent now, unless the
        object moved on since. The object is not read again: that would take back what the command recorded of it."""
        from ..handoff import EFFECT_PREFIX, effect_id
        self._stale |= {effect_id(e) for e in out.events if e.type == "EffectRequested"
                        and not self.store.version(EFFECT_PREFIX + effect_id(e)) and self._moved_since(e.stream, e.version)}

    def _calls_upstream(self, action: str) -> bool:
        from ..kernel import UPSTREAM
        spec = self.d.actions.get(action)
        return spec is not None and any((e.call or "").startswith(UPSTREAM) for e in spec.effects)

    def _held(self, cmd: Command) -> Outcome | None:
        """Why the upstream call this command makes may not be sent (ADR-0074 §2), or None: an open
        call on the object, or on another its rules read, before anything is read; then
        `before_call`; then the rules' other objects again, on what that read."""
        if cmd.target is None:
            return None
        if (why := self._own_unsettled(cmd.target)) is not None:
            return why
        if (others := self._reads_unsettled(cmd)):
            if self.look_again is None or self._dispatching or self._settling:
                return self.another_unsettled(cmd.action)
            depth, self._reaction_depth = self._reaction_depth, 0       # what they set off is not this command's
            try:
                for oid in others:             # the server may show by now what they did
                    self.look_again(oid)
            finally:
                self._reaction_depth = depth
            if (why := self._own_unsettled(cmd.target)) is not None:     # settling them may set a call off here
                return why
            if self._reads_unsettled(cmd):
                return self.another_unsettled(cmd.action)
        if self.before_call is not None and (why := self.before_call(cmd.action, cmd.target, cmd.actor)) is not None:
            return why
        if self._reads_unsettled(cmd):
            return self.another_unsettled(cmd.action)
        return self.after_read(cmd) if self.after_read is not None else None

    def _own_unsettled(self, oid: str) -> Outcome | None:
        from ..handoff import open_effects, unsent_effects, waiting_effects
        held = [e for e in open_effects(self.store, oid) if e not in self._settling]
        if held:
            return Outcome("denied", "unknown", fixed(
                f"Refused: an earlier call on {oid} got no answer, so it may have happened ({held[0]})",
                "find out first: `toprope-proxy --resolve` reads it back, or a person decides with "
                f"`--resolve-unknown {held[0]} --happened yes|no`"), held=True)
        if (waits := waiting_effects(self.store, oid)) and not self._settling:
            return Outcome("denied", "unknown", fixed(
                f"Refused: an earlier action on {oid} still has a call to send ({waits[0]})",
                "`toprope-proxy --resolve` sends it, or a person drops it with "
                f"`--resolve-unknown {waits[0]} --happened no`"), held=True)
        if self._sends_upstream() and (lost := [e for e in unsent_effects(self.store, oid) if e not in self._mine]):
            return Outcome("denied", "unknown", fixed(
                f"Refused: an earlier action on {oid} was allowed, but the proxy stopped before it was sent ({lost[0]})",
                "send that same call again with its key, or run `toprope-proxy --resolve`, which records that it did not happen"),
                held=True)
        return None

    def _sends_upstream(self) -> bool:
        """Whether this process sends upstream calls. One that does not leaves each unsent, by design."""
        from ..kernel import UPSTREAM_SERVICES
        return self.services is not None and bool(UPSTREAM_SERVICES)

    def _reads_unsettled(self, cmd: Command) -> list[str]:
        """The other objects this command's decision reads that have an upstream call not settled yet:
        a limit over several objects would not count it. Empty when the rules refuse the command."""
        from ..handoff import unsettled_elsewhere
        dec, reads = self._model.preview(cmd)
        if not any(e.type == "EffectRequested" for e in dec.events):
            return []
        return sorted({o for e, o in unsettled_elsewhere(
            self.d, self.store, reads, cmd.target or "", unsent=self._sends_upstream()) if e not in self._settling})

    def unanswered(self, oid: str) -> bool:
        """Whether a call on the object may still change it on the server: with no answer, waiting, or allowed and
        not sent. One the server answered is over there, even if its reply was refused here."""
        from ..handoff import EFFECT_PREFIX, open_effects, unsent_effects, waiting_effects
        return bool(waiting_effects(self.store, oid) or unsent_effects(self.store, oid)) or any(
            all(e.type != "EffectAnswered" for e in self.store.read(EFFECT_PREFIX + i)) for i in open_effects(self.store, oid))

    @staticmethod
    def another_unsettled(action: str) -> Outcome:
        # which object is not said: the caller may not see it (ADR-0073)
        return Outcome("denied", "unknown", fixed(
            f"Refused: a rule of {action} reads another object, which has an earlier call that is not settled",
            "it may still be running: ask again in a moment. If it stays, `toprope-proxy --resolve` lists such calls and settles those it can, or a person decides with "
            "`--resolve-unknown <effect> --happened yes|no`; then ask again"), held=True)

    def _as_seen(self, o: Outcome, oid: str, who: Caller) -> Outcome:
        """The outcome with the object's state as the caller may see it (ADR-0073 §2): an outcome
        carries the state it left, and that is a read like any other."""
        if o.state is None:
            return o
        found = self._model.lookup(oid)
        if found is None:
            return o
        return dataclasses.replace(o, state=visible(self.d, found[0], o.state, who, self.may_read))

    # -- the host records what it saw or what happened outside -----------------------------------
    def record(self, action: str, target: str, params: dict[str, Any] | None = None, *,
               idempotency_key: str) -> Outcome:
        """Record, as `system`, a fact the host read (a platform's current value) or the result of
        a call made outside (applied, failed, unknown). Only an action whose actor rule names
        `system` can be recorded, and the same key records it once. Everything else goes through
        the same gate as `submit`: preconditions, the transition matrix and invariants."""
        from ..semantics.model import SYSTEM
        spec = self.d.actions.get(action)
        if spec is None:
            return Outcome("rejected", "unknown-action", no_action(action))
        if not idempotency_key:
            return Outcome("rejected", "invalid-command", fixed(
                "A record needs an idempotency key.",
                "key it by what was seen or returned, so the same fact is recorded once"))
        bad = self._model.interp.invalid_params(spec, dict(params or {}))
        if bad:
            return Outcome("rejected", "invalid-command", bad)
        if not any(getattr(r, "role", r) == SYSTEM.roles[0] for r in spec.actor):
            return Outcome("denied", "not-system", fixed(
                f"{action} is not one the host may record: its actor rule does not name `system`.",
                f"add `system` to {action}'s `actor` in the declaration, or record another action"))
        return self._as_system(action, target, idempotency_key, params=params)

    # -- the system acts: timers and reactions (ADR-0059) ---------------------------------------
    REACTION_DEPTH = 3

    def _as_system(self, action: str, target: str, key: str, causation: str | None = None,
                   params: dict[str, Any] | None = None, wait: float = 0) -> Outcome:
        from ..semantics.model import SYSTEM
        cmd = Command(SYSTEM, action, target, dict(params or {}), key, self.clock(), causation=causation)
        return self._command(cmd, wait)

    # -- operations: one request that writes several objects in order (ADR-0060 §2) ------------
    def run_operation(self, credentials: str | None, name: str, params: dict[str, Any] | None,
                      run_id: str) -> list[dict[str, Any]]:
        """Take an operation's steps in order, as `system` (its worker), each with the key
        `op:<run_id>:<k>`. It stops at the first step that is not admitted. Called again with the
        same `run_id`, it resumes: a written step returns its stored outcome and is not applied
        twice. It is not a durable engine: whatever runs it (a worker, a scheduler) calls it again
        after a stop. A fan-out step (ADR-0066 §3) is taken once per item, with the key
        `op:<run_id>:<k>:<item>`, so a resumed run skips the items already written."""
        from ..expr import EvalError, NotRecorded
        from ..semantics.model import SYSTEM
        from ..semantics.refusals import fan_out_not_recorded
        op = self.d.operations.get(name)
        if op is None:
            return [{"status": "rejected", "code": "unknown-operation",
                     "reason": fixed(f"No operation named {name!r}.", "use one the declaration's `operations` lists")}]
        caller = self.identity.resolve(credentials)
        if caller is None:
            return [{"status": "rejected", "code": "unauthenticated",
                     "reason": fixed("Unknown or missing credentials.", "give a token or git identity the identity file lists")}]
        if not set(caller.actor.roles) & set(op.actor):
            return [{"status": "denied", "code": "actor",
                     "reason": fixed(f"{name} is started by {', '.join(op.actor)}.", "ask someone with one of those roles")}]
        params = dict(params or {})
        bad = next((p for p, spec in op.params.items() if not spec.optional and p not in params), None)
        if bad:
            return [{"status": "rejected", "code": "invalid-command",
                     "reason": fixed(f"{name} needs the param {bad}.", f"send the operation again with a value for {bad}")}]
        from ..semantics.fanout import step_command, step_items, step_key
        interp, out = self._model.interp, []
        for k, step in enumerate(op.steps):
            stop = None
            try:                    # a fan-out step's items are read when it is reached (ADR-0066 §3)
                items = step_items(self.d, interp, op, step, params, SYSTEM, self._model.lookup,
                                   loads=self.before_call is not None and self._calls_upstream(step.do))
            except NotRecorded as e:       # no further item is sent, so that the same run can go on (ADR-0078)
                shown = all(self.may_read(t, None, caller) for t in (e.obj, e.owner))
                stop = {"step": k + 1, "action": step.do, "status": "rejected", "code": "not-recorded",
                        "reason": fan_out_not_recorded(k + 1, name, e.obj, e.ids if shown else ())}
                items = e.listed           # what this run did before the list grew is answered from its keys
            except EvalError as e:
                out.append({"step": k + 1, "action": step.do, "status": "rejected", "code": "invalid-command",
                            "reason": fixed(f"step {k + 1} of {name}: {e}", "fix the step's `from` and `for_each`, "
                                            "or the params")})
                return out
            for item in ([None] if items is None else items):     # an empty set passes the step
                try:
                    target, sparams = step_command(interp, step, params, SYSTEM, item)
                except EvalError as e:
                    out.append({"step": k + 1, "action": step.do, "status": "rejected", "code": "invalid-command",
                                "reason": fixed(f"step {k + 1} of {name}: {e}", "fix the step's expressions, or the params")})
                    return out
                key = step_key(run_id, k, item)
                if stop is not None and not self.store.claimed((SYSTEM.id, step.do, str(target), key)):
                    continue
                o = self._as_system(step.do, str(target), key, f"operation:{name}:{run_id}", sparams)
                out.append({"step": k + 1, "action": step.do, "target": target, "status": o.status, "code": o.code,
                            "reason": o.reason, **({"item": item} if item is not None else {})})
                if not o.ok:
                    return out
            if stop is not None:
                return [*out, stop]
        return out

    def tick(self) -> list[dict[str, Any]]:
        """Fire every due timer (ADR-0059): an object that has been in a timer's `in_state` for its
        `after` gets the timer's action, taken by `system`, once per entry into that state. Safe to
        run as often as wanted: the key names the entry, so a fired timer never fires twice."""
        from ..semantics.model import project
        now, report = self.clock(), self.retry_held()
        for tid, t in self.d.timers.items():
            tr = self.d.transitions.get(t.on)
            if tr is None:
                continue
            for oid in self.store.streams_of(t.on):
                state = self._model.state(oid) or {}       # read when it is judged: others go on during a call before it
                if state.get(tr.field) != t.in_state:
                    if (key := self._stopped_timer(tid, t, oid)) is not None:
                        out = self._as_system(t.do, oid, key)
                        report.append({"timer": tid, "object": oid, "action": t.do, "status": out.status, "code": out.code})
                    continue
                entered_v, entered_at, before = None, None, None
                domain = [e for e in self.store.read(oid) if e.kind == "domain"]
                for i, e in enumerate(domain):
                    now_v = (project(domain[:i + 1]) or {}).get(tr.field)
                    if now_v == t.in_state and before != t.in_state:
                        entered_v, entered_at = e.version, e.at
                    before = now_v
                delay = t.after.seconds(state)
                if entered_at is None or delay is None:
                    continue
                at = entered_at if entered_at.tzinfo else entered_at.replace(tzinfo=timezone.utc)
                if (now - at).total_seconds() < delay:
                    continue
                out = self._as_system(t.do, oid, f"timer:{tid}:{oid}:{entered_v}")
                report.append({"timer": tid, "object": oid, "action": t.do, "status": out.status, "code": out.code})
        return report

    def _stopped_timer(self, tid: str, t: Any, oid: str) -> str | None:
        """The key of the timer's last firing on an object it moved on, if its process stopped before it stored the
        outcome or sent the call."""
        from ..handoff import EFFECT_PREFIX, effect_id
        from ..semantics.model import SYSTEM
        if self.gate is None:
            return None
        evs = self.store.read(oid)
        key = next((e.key for e in reversed(evs) if (e.key or "").startswith(f"timer:{tid}:{oid}:")), None)
        if key is None:
            return None
        unsent = self._sends_upstream() and any(e.key == key and e.type == "EffectRequested" and e.payload["service"].startswith("mcp:")
                                                and not self.store.version(EFFECT_PREFIX + effect_id(e)) for e in evs)
        return key if unsent or self.store.kept((SYSTEM.id, t.do, oid, key)) == "pending" else None

    def _react(self, out: Outcome) -> None:
        """Issue the reactions a successful command triggers (ADR-0059): for each changed object,
        each reaction on its type whose `when` became true, its action on every object `to` names."""
        from ..semantics.interpreter import ObjectView
        from ..semantics.model import SYSTEM, project
        if not self.d.reactions or not out.ok:
            return
        if self._reaction_depth >= self.REACTION_DEPTH:
            for e in out.events:
                if e.kind == "domain" and any(r.on == e.aggregate for r in self.d.reactions.values()):
                    self.store.append_attempt(Event(
                        "ReactionDepthReached", e.stream, e.aggregate, at=self.clock(), actor=SYSTEM.ref(),
                        payload={"code": "reaction-depth", "depth": self._reaction_depth}, kind="attempt"))
            return
        lookup = self._model.lookup
        for e in [e for e in out.events if e.kind == "domain"]:
            domain = [x for x in self.store.read(e.stream) if x.kind == "domain"]
            k = next((i for i, x in enumerate(domain) if x.version == e.version), None)
            if k is None:
                continue
            old, new = project(domain[:k]), project(domain[:k + 1])
            for rid, r in self.d.reactions.items():
                if r.on != e.aggregate:
                    continue
                views = {n: ObjectView(self.d, r.on, st, lookup) if st is not None else None
                         for n, st in (("old", old), ("new", new))}

                # What could not be told before counts as not true: a second reaction, which the gate
                # decides again, is better than one that is lost (ADR-0077).
                if not self._when(r, old, new, new, note=(rid, e)) or self._when(r, old, new, old):
                    continue
                link, unreached = self.d.links.get(r.to.strip()), False      # referrers() gives recorded objects only
                for oid in self._reached(r, views["new"]):
                    self._reaction_depth += 1
                    key = f"reaction:{rid}:{e.stream}@{e.version}:{oid}"
                    try:
                        o = self._as_system(r.do, oid, key, causation=f"reaction:{rid}")
                    finally:
                        self._reaction_depth -= 1
                    if o.held:                 # its trigger will not come again: kept for `retry_held`
                        self._note_held("ReactionHeld", rid, e.stream, oid, key, code=o.code, at=e.version,
                                        depth=self._reaction_depth + 1)
                    # An action that reads its object from another system records it: asked after, not before.
                    unreached |= link is not None and not (o.ok or o.held) and (lookup(oid) or ("",))[0] != link.to
                if unreached and link:     # the change is made, so there is nothing to refuse (ADR-0078)
                    self._note_held("ReactionUnreached", rid, e.stream, e.stream, f"reaction:{rid}:{e.stream}@{e.version}:unreached",
                                    code="not-recorded", missing=link.to)

    def _when(self, r: Any, old: Any, new: Any, state: Any, note: tuple[str, Event] | None = None) -> bool | None:
        """Whether a reaction's `when` holds with `state` as its target. False if it cannot be read.
        None if it ranges over an object not recorded here (ADR-0077); with `note` (the reaction and
        the event), that is noted on the changed object, by type: who reads the note may not read them."""
        from ..expr import Env, EvalError, NotRecorded, evaluate, parse
        from ..semantics.interpreter import ObjectView
        if state is None:
            return False

        def view(st: Any) -> Any:
            return ObjectView(self.d, r.on, st, self._model.lookup) if st is not None else None
        target = view(state)
        env = Env({"new": target, "old": view(old), "target": target, "actor": None, "params": {}}, clock=self.clock,
                  functions={"referrers": self._model.interp._referrers(target)})
        try:
            return evaluate(parse(r.when), env) is True
        except NotRecorded as e:
            if note is not None:
                rid, ev = note
                self._note_held("ReactionUndecided", rid, ev.stream, ev.stream, f"reaction:{rid}:{ev.stream}@{ev.version}",
                                code="not-recorded", missing=e.obj)
            return None
        except EvalError:
            return False                       # fail closed: no reaction

    def _note_held(self, etype: str, rid: str, source: str, oid: str, key: str, **more: Any) -> None:
        """Note on the object that set a reaction off that it was held, dropped, or not decided."""
        from ..semantics.model import SYSTEM
        if not any(a.type == etype and a.payload.get("key") == key for a in self.store.read_attempts(source)):
            r = self.d.reactions[rid]
            self.store.append_attempt(Event(
                etype, source, r.on, kind="attempt", at=self.clock(), actor=SYSTEM.ref(),
                domain_version=self.d.version, causation=f"reaction:{rid}",
                payload={"action": r.do, "object": oid, "reaction": rid, "key": key, **more}))
            if etype == "ReactionHeld" and more.get("code") in ("unknown", "still-running"):     # not a page that could not be read
                self._noted.append((rid, source, key))

    def retry_held(self, only: list[tuple[str, str, str]] | None = None) -> list[dict[str, Any]]:
        """Take each reaction that was held (ADR-0074 §2) and is not decided yet. As a timer, it
        still needs its reason: when `when` no longer holds, or the reaction no longer reaches the
        object, it is dropped, and noted. Only a process that can make the call takes one. `tick`
        and `toprope-proxy --resolve` call this; a command that ends does, for the ones (`only`) it
        held behind a call: their reason held a moment ago, and may have been a stage that call's
        reply ended, so only the action's own rules are asked. Each runs at the depth it was held at."""
        from ..kernel import service
        from ..semantics.interpreter import ObjectView
        from ..semantics.model import SYSTEM, project
        report: list[dict[str, Any]] = []
        for rid, r in self.d.reactions.items():
            calls = [e.call for e in self.d.actions[r.do].effects if e.call]
            if self.services is None or not all(service(c) for c in calls):
                continue
            for source in list(self.store.streams_of(r.on)) if only is None else list(
                    dict.fromkeys(src for i, src, _ in only if i == rid)):
                notes = self.store.read_attempts(source)
                dropped = {a.payload["key"] for a in notes if a.type == "ReactionDropped"}
                for a in notes:
                    if a.type != "ReactionHeld" or a.payload.get("reaction") != rid:
                        continue
                    key, oid = a.payload["key"], a.payload["object"]
                    kept = self.store.kept((SYSTEM.id, r.do, oid, key))
                    # Claimed, without an outcome: over a gate, its process may have stopped, and the gate tells.
                    if key in dropped or (kept is not None and (kept != "pending" or self.gate is None)) or (
                            only is not None and (rid, source, key) not in only):
                        continue
                    taken = kept is not None and ((was := self._model.written(SYSTEM.id, r.do, oid, key)) is not None
                                                      and was.code != "stopped")
                    line = {"timer": None, "reaction": rid, "object": oid, "action": r.do}
                    if (now := self._model.state(source)) is None:       # as in `tick`: read when it is judged
                        continue
                    try:
                        old = project([e for e in self.store.read(source) if e.kind == "domain" and e.version < a.payload["at"]])
                        holds = self._when(r, old, now, now) if only is None and not taken else True
                        if holds is None:          # not "no longer true": kept until it can be told
                            report.append({**line, "status": "held", "code": "not-recorded"})
                            continue
                        if only is None and not taken and not (
                                holds
                                and oid in self._reached(r, ObjectView(self.d, r.on, now, self._model.lookup))):
                            self._note_held("ReactionDropped", rid, source, oid, key)
                            report.append({**line, "status": "dropped", "code": "no-longer-true"})
                            continue
                        self._let_go()         # of what the last one held, so that this one may wait for its own
                        depth, self._reaction_depth = self._reaction_depth, a.payload.get("depth", 0)
                        try:
                            o = self._as_system(r.do, oid, key, causation=f"reaction:{rid}",
                                                wait=0 if only is None else self.wait)
                        finally:
                            self._reaction_depth = depth
                        report.append({**line, "status": o.status, "code": o.code})
                    except Exception as e:       # noqa: BLE001 - one that fails does not stop the others
                        report.append({**line, "status": "error", "code": type(e).__name__})
        return report

    def _reached(self, r: Any, view: Any) -> list[str]:
        import re
        m = re.fullmatch(r"""referrers\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\)""", r.to.strip())
        if m:
            return [v["id"] for v in self._model.interp._referrers(view)(m.group(1))]
        v = view._s.get(r.to.strip()) if view is not None else None
        return [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]

    def _after(self, out: Outcome) -> Outcome:
        """Step 12: send the outbox after the append, then issue the reactions it triggers
        (ADR-0059). Neither changes the sender's outcome."""
        from ..handoff import effect_id
        top = not (self._dispatching or self._settling or self._reaction_depth)
        self._mine |= {effect_id(e) for e in out.events if e.type == "EffectRequested"}
        self._send_and_react(out)
        while top and self._noted:
            noted, self._noted = self._noted, []       # held behind a call this command made: it may be settled now
            self.retry_held(noted)
        return out

    def _send_and_react(self, out: Outcome) -> None:
        if self.leave_unsent:                  # before the reactions are decided, so that they count them
            from ..handoff import Outbox, pending_of
            Outbox(self).leave_waiting([pending_of(e) for e in out.events if e.kind == "outbox"])
        self._react(out)
        if ((self.transport is not None or self.services is not None)
                and any(e.kind == "outbox" for e in out.events)):
            if self._dispatching:              # an upstream call holds its object: sent after the one it is at
                self._later += [(self._reaction_depth, e) for e in out.events if e.type == "EffectRequested"
                                and e.payload["service"].startswith("mcp:")]
                return
            try:
                self._dispatch_events(list(out.events))
            except Exception:    # pending entries are retried by the next dispatch()
                pass

    def _dispatch_events(self, events: list[Event], limit: int = 100) -> list[dict[str, Any]]:
        """Send the outbox entries these events created, then those their kernel replies
        create, without scanning the store (`dispatch()` does that, for retries). Each runs at the
        reaction depth it was made at, so reactions that go through calls stop where others do."""
        from ..handoff import Outbox, pending_of
        box, report = Outbox(self), []
        start = self._reaction_depth
        queue = [(start, pending_of(e)) for e in events if e.kind == "outbox"]
        seen: set[str] = set()                 # an entry is tried once in a dispatch
        with self.frame():
            self._dispatching, self._later = True, []
            try:
                while queue and len(report) < limit:
                    self._reaction_depth, p = queue.pop(0)
                    if p.id not in seen:
                        seen.add(p.id)
                        rep, follow = box.process(p, self.transport, self.services)
                        if rep is not None:
                            report.append(rep)
                        queue += [(self._reaction_depth, pending_of(e)) for e in follow if e.kind == "outbox"]
                    later, self._later = self._later, []
                    queue += [(depth, pending_of(e)) for depth, e in later]
                box.leave_waiting([p for _, p in queue])           # over the limit
            finally:
                self._dispatching, self._reaction_depth = False, start
        return report

    def dispatch(self, rounds: int = 20) -> list[dict[str, Any]]:
        """Send every pending outbox entry: handoffs through the transport, kernel calls through
        the services. A reply may call again; that is sent in the next round, up to `rounds`."""
        from ..handoff import Outbox
        if self.transport is None and self.services is None:
            raise RuntimeError(fixed("no handoff transport or kernel services configured",
                                     "give the execution a transport or kernel services before dispatching"))
        report: list[dict[str, Any]] = []
        with self.frame():
            self._dispatching = True
            try:
                for _ in range(rounds):
                    done = Outbox(self).dispatch(self.transport, self.services)
                    report += done
                    if not any(r["result"] != "pending" for r in done):
                        break
            finally:
                self._dispatching = False
        return report

    def receive_kernel_reply(self, effect_id: str, action: str, target: str,
                             params: dict[str, Any], requested_at: int | None = None,
                             key: str | None = None) -> Outcome:
        """A kernel service's result (ADR-0028): a command from `external:kernel` to the reply
        action, keyed by the effect id, so it is applied at most once. It goes through the
        domain's rules like any other command. Only the outbox calls this. `requested_at` is
        the version of the target's stream that holds the call: a reply that comes after the
        target left the state it was called in is late, recorded and not applied. `key` replaces
        the effect id as the key, to ask again after a reply that was refused."""
        from ..kernel import KERNEL
        spec = self.d.actions.get(action)
        if spec is None:
            return Outcome("rejected", "unknown-action", no_action(action))
        bad = self._model.interp.invalid_params(spec, dict(params))
        if bad:
            return Outcome("rejected", "invalid-command", bad)
        late = self._moved_since(target, requested_at) if requested_at is not None else None
        if late:
            return Outcome("denied", "late-reply", late)
        cmd = Command(Actor(KERNEL, "system", (KERNEL,)), action, target, dict(params), key or effect_id,
                      self.clock(), causation=effect_id)
        self._settling.add(effect_id)          # what the reply sets off is not held by its own call
        try:
            return self._after(self._model.execute(cmd))
        finally:
            self._settling.discard(effect_id)

    def _moved_since(self, target: str, version: int) -> str | None:
        """Why a reply is late: after the call, someone other than the kernel (a person, an
        agent, a handoff) moved the target out of its state (its matrix field). Another reply
        of the same call's action may move it: that is the action's own result, not moving on."""
        from ..kernel import KERNEL
        from ..semantics.model import project
        evs = self.store.read(target)
        tr = self.d.transitions.get(evs[0].aggregate) if evs else None
        if tr is None:
            return None
        domain = [e for e in evs if e.kind == "domain"]
        then = (project([e for e in domain if e.version <= version]) or {}).get(tr.field)
        for i, e in enumerate(domain):
            if e.version <= version or (e.actor or {}).get("id") == KERNEL:
                continue
            before = (project(domain[:i]) or {}).get(tr.field)
            after = (project(domain[:i + 1]) or {}).get(tr.field)
            if before != after:
                return fixed(f"Late reply: {target} was {then} when the kernel was called; "
                             f"{(e.payload or {}).get('action')} moved it to {after} since. "
                             "The reply is recorded, not applied.",
                             f"take the action that calls the kernel again from {after}, if it still applies")
        return None

    def receive_handoff(self, handoff: str, action: str, target: str, params: dict[str, Any],
                        handoff_id: str, origin: dict[str, Any] | None) -> Outcome:
        """A command from another domain's handoff (step 12). `handoff` is
        `<sender domain>.<handoff name>`; the actor is `system` with id `handoff:<that>`
        (ADR-0026), on behalf of the originating person, keyed by the handoff id. In-process
        transports call this; it never goes through credentials, so no caller can impersonate it."""
        spec = self.d.actions.get(action)
        if spec is None:
            return Outcome("rejected", "unknown-action", no_action(action))
        bad = self._model.interp.invalid_params(spec, dict(params or {}))
        if bad:
            return Outcome("rejected", "invalid-command", bad)
        actor = Actor(f"handoff:{handoff}", "system", ("system",))
        if self.accepts is not None and handoff not in self.accepts.get(action, set()):
            reason = fixed(f"{handoff} is not wired to {action} in this composition.",
                           f"wire the handoff to {action} in the composition, or send it to an action it is wired to")
            self.store.append_attempt(Event(
                "DeniedAttempt", target, spec.object_type, kind="attempt", at=self.clock(), actor=actor.ref(),
                domain_version=self.d.version, causation=handoff_id,
                payload={"action": action, "code": "actor", "reason": reason, "params": dict(params or {})}))
            return Outcome("denied", "actor", reason)
        principal = Actor(origin["id"], "person") if origin else None
        cmd = Command(actor, action, target, dict(params or {}), handoff_id, self.clock(),
                      on_behalf_of=principal, causation=handoff_id)
        return self._after(self._execute(cmd))

    def seed_world(self) -> int:
        """Load the declaration's fixtures into an empty store. Idempotent: existing ids are
        skipped. Returns the number of objects seeded."""
        n = 0
        for fx in self.d.world.fixtures:
            ((obj, data),) = fx.items()
            n += self._model.seed(obj, data, only_if_new=True)
        return n

    def seed(self, obj: str, data: dict[str, Any]) -> bool:
        """Load one object as a system-created fixture (not through an action), only if its id
        is new. For fixtures and harness setup; never exposed to callers."""
        return self._model.seed(obj, data, only_if_new=True)

    # -- reads -------------------------------------------------------------------------------
    def state(self, oid: str) -> dict[str, Any] | None:
        return self._model.state(oid)

    def lookup(self, oid: str) -> tuple[str, dict[str, Any]] | None:
        """(object type, state) of an object, or None."""
        return self._model.lookup(oid)

    def history(self, oid: str) -> list[Event]:
        return self.store.read(oid)

    def _actor_may_read(self, obj: str, prop: str, actor: Actor, principal: Actor | None) -> bool:
        if actor.kind not in ("person", "agent"):
            return True                   # system, the kernel and handoffs read everything
        # A rule reads only who acts and for whom; a Caller would also demand the agent's grant.
        who = SimpleNamespace(actor=actor, on_behalf_of=principal if actor.kind == "agent" else None)
        return self.may_read(obj, prop, who)  # type: ignore[arg-type]

    def view(self, oid: str, who: Caller) -> dict[str, Any] | None:
        """The object as `who` may see it, or None (not found, or not readable). Every surface
        that shows an object to a caller uses this, never `state` (ADR-0073 §2)."""
        found = self._model.lookup(oid)
        return None if found is None else visible(self.d, found[0], found[1], who, self.may_read)

    def view_history(self, oid: str, who: Caller) -> list[Event]:
        """The object's events as `who` may see them (ADR-0073 §2)."""
        found = self._model.lookup(oid)
        if found is None:
            return []
        return visible_events(self.d, found[0], self.store.read(oid), who, self.may_read)

    def attempts(self, oid: str) -> list[Event]:
        return self.store.read_attempts(oid)

    def view_attempts(self, oid: str, who: Caller) -> list[Event]:
        """The object's denied attempts as `who` may see them (ADR-0073 §2). A refusal was written
        for the actor it refused, with the values that actor could read; when `who` may not read
        some of the object, another actor's refusal and params are left out."""
        found = self._model.lookup(oid)
        if found is None or visible(self.d, found[0], found[1], who, self.may_read) is None:
            return []
        events = self.store.read_attempts(oid)
        if not hidden(self.d, found[0], who, self.may_read):
            return events
        mine = {who.actor.id}
        return [e if (e.actor or {}).get("id") in mine else
                dataclasses.replace(e, payload={**e.payload, "reason": fixed("another caller's refusal is hidden: it may name values you may not read",
                                                                "ask someone who may read the object"),
                                                "params": "hidden"})
                for e in events]

    def action_options(self, oid: str, who: Caller) -> dict[str, tuple[str, str] | None]:
        """Each action on `oid`, and why the caller cannot take it now (None: they can)."""
        found = self._model.lookup(oid)
        if found is None or visible(self.d, found[0], found[1], who, self.may_read) is None:
            return {}                     # an object the caller may not read is not found (ADR-0073 §2)
        return self._model.interp.action_options(found[0], found[1], who.actor, self._model.lookup,
                                                 who.on_behalf_of, who.grant)

    def allowed_actions(self, oid: str, who: Actor | Caller) -> list[str]:
        """Actions the caller could take on `oid` now. Pass the resolved Caller for an agent, so
        its principal and grant are applied as they would be at submit time."""
        if isinstance(who, Caller):
            if self.view(oid, who) is None:
                return []                 # an object the caller may not read is not found (ADR-0073 §2)
            return self._model.allowed_actions(oid, who.actor, who.on_behalf_of, who.grant)
        return self._model.allowed_actions(oid, who)


__all__ = ["Execution"]
