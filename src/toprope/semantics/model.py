"""The reference model: interpreter + event store, implementing steps 1-3 and 11.

Execution (M0a sub-PR 4) adds the Identity port and durable stores on top of the same flow.
"""

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from ..decl.models import Domain
from ..store import ConcurrencyError, EventStore, MemoryEventStore
from ..errors import fixed
from .interpreter import UNKNOWN_ACTOR, Interpreter
from .types import Actor, Command, Event, Grant, Outcome

SYSTEM = Actor("system", "system", ("system",))
MAX_RETRIES = 3
RESERVATION = "reservation:"     # a reservation's stream per key (ADR-0062 §2)


class _Refused(Exception):
    """A reservation refuses the command: the key is full, closed, or held against a `blocks`."""


def project(events: list[Event]) -> dict[str, Any] | None:
    """Pure fold of a stream's domain events into current state (replay parity, ADR-0012)."""
    state: dict[str, Any] | None = None
    for ev in events:
        if ev.kind != "domain":
            continue
        state = {**(state or {}), **copy.deepcopy(ev.payload["changes"])}
    return state


class ReferenceModel:
    def __init__(self, domain: Domain, store: EventStore | None = None,
                 clock: Callable[[], datetime] | None = None, seed_world: bool = True):
        self.d = domain
        self.store = store or MemoryEventStore()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.interp = Interpreter(domain, self.clock)
        self._waiting: dict[str, set[tuple[str, str]]] = {}      # object not loaded yet -> claims whose key goes through it
        self.interp.scan = self.scan          # `referrers()` reads every object of a type (ADR-0059)
        if seed_world:
            for fx in domain.world.fixtures:
                ((obj, data),) = fx.items()
                self.seed(obj, data)

    # -- state -------------------------------------------------------------------------
    def seed(self, obj: str, data: dict[str, Any], only_if_new: bool = False) -> bool:
        """Load a fixture as a system-created object (not through an action). With
        `only_if_new`, it appends only at version 0, and returns False if the object already
        exists (another process may be seeding concurrently)."""
        oid = data["id"]
        from .interpreter import RESERVED_ID_PREFIXES
        if str(oid).startswith(RESERVED_ID_PREFIXES):
            raise ValueError(fixed(f"object ids may not start with {RESERVED_ID_PREFIXES}: {oid}",
                                   "give the fixture an id without that prefix"))
        ev = Event(f"{obj}Created", oid, obj, at=self.clock(), actor=SYSTEM.ref(),
                   payload={"changes": copy.deepcopy(data), "params": {}, "action": None, "fixture": True},
                   domain_version=self.d.version)
        if only_if_new:
            try:
                self.store.append(oid, 0, [ev])
            except ConcurrencyError:                 # it is there: a claim it still waits for is kept across a restart
                if (now := self.lookup(oid)) is not None:
                    for rid, r in self.d.reservations.items():
                        if r.on == now[0]:
                            self._seed_claim(rid, r, *now, wait=True)
                return False
            self._seed_claims(obj, data)
            return True
        self.store.append(oid, self.store.version(oid), [ev])
        self._seed_claims(obj, data)
        return True

    # -- reservations (ADR-0015, ADR-0062 §2) ---------------------------------------------------
    def _key(self, r: Any, obj: str, state: dict[str, Any] | None, lookup: Any = None) -> str | None:
        from ..expr import EvalError, evaluate, parse
        from .interpreter import ObjectView
        if state is None:
            return None
        try:
            v = evaluate(parse(r.key), self.interp._env(ObjectView(self.d, obj, state, lookup or self.lookup), None, {}))
        except EvalError:
            return None
        if hasattr(v, "get") and not isinstance(v, str):          # a linked object: the key is its id
            v = v.get("id")
        return v if isinstance(v, str) and v else None

    def _holding(self, r: Any, obj: str, state: dict[str, Any] | None) -> str | None:
        """The key an object in this state holds a claim on, or None."""
        tr = self.d.transitions.get(obj)
        if state is None or tr is None or state.get(tr.field) not in r.while_in:
            return None
        return self._key(r, obj, state)

    def reservation(self, rid: str, key: str) -> tuple[int, set[str], bool]:
        """(the stream's version, the holders, whether a `blocks` action closed the key)."""
        evs = self.store.read(f"{RESERVATION}{rid}:{key}")
        holders: set[str] = set()
        closed = False
        for e in evs:
            h = e.payload.get("holder")
            if e.type == "Claimed":
                holders.add(h)
            elif e.type == "Released":
                holders.discard(h)
            elif e.type == "Closed":
                closed = True
            elif e.type == "Reopened":
                closed = False
        return len(evs), holders, closed

    def _res_event(self, kind: str, rid: str, key: str, holder: str | None, actor: Any) -> Event:
        stream = f"{RESERVATION}{rid}:{key}"
        return Event(kind, stream, "Reservation", at=self.clock(), actor=actor, kind="reservation",
                     payload={"reservation": rid, "key": key, "holder": holder}, domain_version=self.d.version)

    def _seed_claims(self, obj: str, data: dict[str, Any]) -> None:
        """An object loaded in a `while_in` state holds its claim, as if it had moved there. Where its key goes
        through an object that is not there yet, it holds the claim once that object is. That records what is so:
        it does not ask whether the key is full or closed, as loading an object never did."""
        for rid, r in self.d.reservations.items():
            if r.on == obj:
                self._seed_claim(rid, r, obj, data)
        self._claim_waiting(data["id"])

    def _claim_waiting(self, there: str) -> None:
        """The claims that waited for this object, which is there now."""
        for rid, oid in sorted(self._waiting.pop(there, ())):
            if (now := self.lookup(oid)) is not None:
                self._seed_claim(rid, self.d.reservations[rid], *now)

    def _seed_claim(self, rid: str, r: Any, obj: str, data: dict[str, Any], wait: bool = False) -> None:
        """Make the claim, or note what it waits for (`wait`: only that)."""
        tr, missing = self.d.transitions.get(obj), set()
        if tr is None or data.get(tr.field) not in r.while_in:
            return

        def lookup(oid: str) -> Any:
            found = self.lookup(oid)
            if found is None:
                missing.add(oid)
            return found
        key = self._key(r, obj, data, lookup)
        if key is None:
            for oid in missing:
                self._waiting.setdefault(oid, set()).add((rid, data["id"]))
            return
        while not wait:
            v, holders, _ = self.reservation(rid, key)
            if data["id"] in holders:
                return
            try:
                self.store.append(f"{RESERVATION}{rid}:{key}", v,
                                  [self._res_event("Claimed", rid, key, data["id"], SYSTEM.ref())])
                return
            except ConcurrencyError:                 # a command claimed the key meanwhile
                continue

    def _plan(self, cmd: Command, obj: str | None, before: dict[str, Any] | None,
              after: dict[str, Any] | None) -> list[tuple[str, str, str, str | None]]:
        """What the command does to reservations: (kind, reservation, key, holder) in a fixed order."""
        ops = []
        for rid, r in sorted(self.d.reservations.items()):
            if r.on == obj:
                old, new = self._holding(r, obj, before), self._holding(r, obj, after)
                if old != new:
                    if old:
                        ops.append(("release", rid, old, cmd.target))
                    if new:
                        ops.append(("claim", rid, new, cmd.target))
            if cmd.action in r.blocks and cmd.target:
                ops.append(("close", rid, cmd.target, None))
        return ops

    def _apply(self, op: tuple[str, str, str, str | None], actor: Any) -> None:
        kind, rid, key, holder = op
        r = self.d.reservations[rid]
        v, holders, closed = self.reservation(rid, key)
        stream = f"{RESERVATION}{rid}:{key}"
        states = ", ".join(r.while_in)
        if kind == "claim":
            if closed:
                raise _Refused(fixed(f"{key} is closed to new {r.on} claims ({rid}): it was taken out of use",
                                     "act on another one"))
            if r.capacity is not None and holder not in holders and len(holders) >= r.capacity:
                raise _Refused(fixed(f"{key} already has {len(holders)} {r.on}(s) in {states} "
                                     f"({', '.join(sorted(holders))}); {rid} allows {r.capacity}",
                                     f"wait until one of them leaves {states}"))
            self.store.append(stream, v, [self._res_event("Claimed", rid, key, holder, actor)])
        elif kind == "release":
            self.store.append(stream, v, [self._res_event("Released", rid, key, holder, actor)])
        else:
            if holders:
                raise _Refused(fixed(f"{key} is held by {len(holders)} {r.on}(s) in {states} "
                                     f"({', '.join(sorted(holders))}) ({rid})",
                                     f"wait until they leave {states}, then try again"))
            self.store.append(stream, v, [self._res_event("Closed", rid, key, None, actor)])

    def _undo(self, applied: list[tuple[str, str, str, str | None]], actor: Any) -> None:
        """Undo what this command did to reservations when its own append did not happen."""
        inverse = {"claim": "Released", "release": "Claimed", "close": "Reopened"}
        for kind, rid, key, holder in reversed(applied):
            stream = f"{RESERVATION}{rid}:{key}"
            while True:
                try:
                    self.store.append(stream, self.store.version(stream),
                                      [self._res_event(inverse[kind], rid, key, holder, actor)])
                    break
                except ConcurrencyError:
                    continue

    def state(self, oid: str) -> dict[str, Any] | None:
        return project(self.store.read(oid))

    def type_of(self, oid: str) -> str | None:
        events = self.store.read(oid)
        return events[0].aggregate if events else None

    def scan(self, obj_type: str) -> list[tuple[str, dict[str, Any]]]:
        """Every object of a type, as it is now: (id, state). A full scan of the streams; an index
        can replace it when a store grows (ADR-0059)."""
        out = []
        for oid in self.store.streams_of(obj_type):          # by type, from the store's index (ADR-0062 §2)
            if (st := project(self.store.read(oid))) is not None:
                out.append((oid, st))
        return out

    def lookup(self, oid: str) -> tuple[str, dict[str, Any]] | None:
        events = self.store.read(oid)
        return (events[0].aggregate, project(events)) if events else None

    # -- commands (docs/semantics.md §2) -------------------------------------------------
    def execute(self, cmd: Command, hold: Callable[[Command], Outcome | None] | None = None, *,
                alone: bool = False) -> Outcome:
        """Decide and record a command. `hold` is asked first, for a command not decided yet: an
        outcome it returns is the answer, and nothing is recorded. It may read a server for minutes,
        so it is asked before the key is claimed: a process stopped in it leaves no key stuck.
        `alone`: the caller holds the target, so no other command on it runs. A key that is claimed
        and has no outcome is then one whose process stopped, and is taken up again."""
        if cmd.actor is None:                                                  # step 1
            return Outcome("rejected", "unauthenticated", UNKNOWN_ACTOR)
        key = None
        if cmd.idempotency_key:                                                # step 2
            key = (cmd.actor.id, cmd.action, cmd.target, cmd.idempotency_key)
        if alone and key is not None and self.store.kept(key) == "pending":
            if (was := self.written(*key)) is None:
                self.store.release(key)            # it changed nothing: decided now, as a new command
            else:
                if was.code != "stopped":
                    self.store.remember(key, was)
                return was
        if hold is not None and (key is None or not self.store.claimed(key)) and (held := hold(cmd)) is not None:
            return held
        if key is not None:
            prev = self.store.claim(key)
            if prev == "pending":
                return Outcome("rejected", "in-progress", fixed("The same command is already being processed.",
                                                                "wait for its outcome, then send it again with the "
                                                                "same idempotency key to read it"))
            if prev is not None:
                return prev
        try:
            out = self._run(cmd, key[-1]) if alone and key is not None else self._run(cmd)
        except BaseException:
            # Never leave a key stuck in "pending", unless it stopped after it was recorded: then `written` has it.
            if key is not None and not (alone and (was := self.written(*key)) is not None and was.code != "stopped"):
                self.store.release(key)
            raise
        if key is not None:
            if out.code == "conflict":
                self.store.release(key)        # transient: the same key may be retried
            else:
                self.store.remember(key, out)
        return out

    def preview(self, cmd: Command) -> tuple[Any, set[tuple[str, str]]]:
        """What the command would be decided as now, and what that decision reads beyond its target
        (`Interpreter.reads`). Nothing is recorded."""
        found, action = self.lookup(cmd.target or ""), self.d.actions.get(cmd.action)
        if found is not None and action is not None and action.creates is None and found[0] != action.object_type:
            found = None
        approvals = self.approvals(cmd.target) if found and action is not None and action.approvals else []
        reads = self.interp.reads = set()

        def lookup(oid: str) -> tuple[str, dict[str, Any]] | None:
            reads.add(("object", oid))
            return self.lookup(oid)
        try:
            return self.interp.decide(cmd, found[1] if found else None, lookup, approvals), reads
        finally:
            self.interp.reads = None

    def written(self, actor: str, action: str, target: str, key: str) -> Outcome | None:
        """What a command whose process stopped before it stored its outcome left on its target, as the
        outcome it would have had. None: nothing. An event of the same actor and action without a key
        may be this command's, written by a version that recorded none: then nobody can tell."""
        evs = self.store.read(target)
        same = [e for e in evs if e.kind in ("domain", "approval") and (e.actor or {}).get("id") == actor
                and e.payload.get("action") == action]
        first = next((e for e in same if e.key == key), None)
        if first is None:
            return None if all(e.key is not None for e in same) else Outcome("rejected", "stopped", fixed(
                f"The process that took this command stopped, and nothing says whether {target} was changed by it.",
                f"read {target}; if it was not, send the command again with a new idempotency key"))
        if first.kind == "approval":
            return Outcome("pending", "approvals", fixed(
                f"Approval of {action} recorded for {first.payload['person']}.", "ask the others it needs to take the same "
                f"action with the same params; any change to {target} first resets the approvals"), None, (first,))
        own = [first]                              # one append: its decision record and its calls come right after it
        for e in evs[first.version:]:
            if e.key != key or e.kind not in ("decision", "outbox"):
                break
            own.append(e)
        return Outcome("ok", state=project(evs[:first.version]), events=tuple(own))

    def _run(self, cmd: Command, key: str | None = None) -> Outcome:
        """`key` is kept with what the command writes, for `written`."""
        action = self.d.actions.get(cmd.action)
        for again in reversed(range(MAX_RETRIES + 1)):
            stream = cmd.target or ""
            v = self.store.version(stream)                                     # step 3
            found = self.lookup(stream) if v else None
            # A target of another object type does not exist for this action, unless the action
            # creates: then the id is taken (rejected: exists).
            state = None if found is None else found[1]
            if found is not None and action is not None and action.creates is None and found[0] != action.object_type:
                state = None
            approvals = self.approvals(stream) if v and action is not None and action.approvals else []
            dec = self.interp.decide(cmd, state, self.lookup, approvals)
            if again and not dec.events and self.store.version(stream) != v:
                continue               # a check that leads back to the object read it after the change, and `state` is from before
            for att in dec.attempts:
                self.store.append_attempt(att)
            if not dec.events:
                return dec.outcome
            obj = action.object_type if action is not None else None
            applied: list[tuple[str, str, str, str | None]] = []
            plan = self.d.reservations and dec.outcome.ok          # a pending approval claims nothing
            try:                                                               # step 8: reservations
                for op in self._plan(cmd, obj, state, dec.outcome.state) if plan else []:
                    self._apply(op, cmd.actor.ref())
                    applied.append(op)
            except ConcurrencyError:
                self._undo(applied, cmd.actor.ref())
                continue
            except _Refused as why:
                self._undo(applied, cmd.actor.ref())
                if again and self.store.version(stream) != v:
                    continue
                denied = self.interp._attempt(cmd, obj or "", "reservation", str(why), state)
                for att in denied.attempts:
                    self.store.append_attempt(att)
                return denied.outcome
            try:                                                               # step 11
                written = self.store.append(stream, v, [dataclasses.replace(e, key=key) for e in dec.events])
            except ConcurrencyError:
                self._undo(applied, cmd.actor.ref())
                continue
            if stream in self._waiting and dec.outcome.ok:
                self._claim_waiting(stream)
            # The state is the one the decision computed. Replay parity (the harness) checks
            # that folding the stored events rebuilds exactly this state.
            return Outcome(dec.outcome.status, dec.outcome.code, dec.outcome.reason,
                           dec.outcome.state, tuple(written))
        return Outcome("rejected", "conflict", fixed(
            f"{cmd.target} kept changing; gave up after {MAX_RETRIES} retries.",
            "send the command again; it is safe with the same key"))

    def approvals(self, oid: str) -> list[Event]:
        """The object's approvals since its last change: any change resets them (ADR-0066 §2)."""
        out: list[Event] = []
        for e in self.store.read(oid):
            if e.kind == "domain":
                out = []
            elif e.kind == "approval":
                out.append(e)
        return out

    def allowed_actions(self, oid: str, actor: Actor, on_behalf_of: Actor | None = None,
                        grant: Grant | None = None) -> list[str]:
        found = self.lookup(oid)
        return [] if found is None else self.interp.allowed_actions(found[0], found[1], actor, self.lookup,
                                                                    on_behalf_of, grant)
