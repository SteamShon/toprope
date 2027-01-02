"""Handoffs: the outbox and its transport (ADR-0022, docs/semantics.md step 12).

The sender's interpreter appends a `HandoffRequested` outbox event atomically with the
action's events. After the append, `Outbox.dispatch` sends each pending request through a
`HandoffTransport` and records the outcome in the sender's store, in a resolution stream
`handoff:<handoff id>`:
- `HandoffDelivered` (the receiver accepted), `HandoffDenied` (the receiver's rules denied
  it: the sender's own rules and proposals can react), or `HandoffFailed` (the mapping could
  not be evaluated, or the receiver rejected the command, e.g. not-found or invalid params).
- A transient outcome (`conflict`, `in-progress`) or a transport error leaves it pending,
  and the next dispatch retries it.

The handoff id is `<handoff name>:<sender stream>@<outbox event version>`. It is the
receiver's idempotency key, so a retry after a crash never delivers twice, and it is the
`causation` recorded on the receiver's events, so the two stores are linked.

A call to an upstream tool (`mcp:`, ADR-0052) cannot be keyed like that: the server may do it twice.
Its stream `effect:<effect id>` gets `EffectSent` before the call (ADR-0074 §2). While it has no
outcome after that, or `EffectUnknown`, the call is open: it may have happened. It is never sent
again by itself, and no other upstream call on its object is sent. `EffectAnswered` says what the
call turned out to be (the server's answer, a read-back, a person), written before the reply runs, so
a process that stops in the reply loses nothing. `EffectWaiting` marks an action's later call that
waits for an earlier one to be settled: it was not sent.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..kernel import KERNEL, UPSTREAM
from ..store import ConcurrencyError, EventStore
from ..types import Event, Outcome
from ..errors import fixed

if TYPE_CHECKING:
    from ..exec import Execution

TRANSIENT = {"conflict", "in-progress"}
RESOLUTION_PREFIX = "handoff:"


class HandoffTransport(ABC):
    @abstractmethod
    def deliver(self, domain: str, handoff: str, action: str, target: str, params: dict[str, Any],
                handoff_id: str, origin: dict[str, Any] | None) -> Outcome:
        """Issue the command in the receiving domain as `system` (`handoff:<sender>.<name>`);
        `handoff` is the qualified `<sender domain>.<handoff name>`."""


class LocalTransport(HandoffTransport):
    """Receiving domains served by Executions in this process."""

    def __init__(self, receivers: dict[str, Execution]):
        self.receivers = dict(receivers)

    def deliver(self, domain, handoff, action, target, params, handoff_id, origin):
        ex = self.receivers.get(domain)
        if ex is None:
            raise LookupError(f"no receiver for domain {domain!r}")
        return ex.receive_handoff(handoff, action, target, params, handoff_id, origin)


EFFECT_PREFIX = "effect:"
OPEN = {"EffectSent", "EffectAnswered", "EffectUnknown"}   # an upstream call's last event, while it is not settled
WAITING = "EffectWaiting"                                  # and while it is not sent yet


@dataclass(frozen=True)
class Pending:
    id: str
    event: Event
    kind: str = "handoff"       # handoff | effect

    @property
    def stream(self) -> str:
        return (RESOLUTION_PREFIX if self.kind == "handoff" else EFFECT_PREFIX) + self.id


def pending_of(e: Event) -> Pending:
    return (Pending(handoff_id(e), e, "handoff") if e.type == "HandoffRequested"
            else Pending(effect_id(e), e, "effect"))


def handoff_id(e: Event) -> str:
    return f"{e.payload['handoff']}:{e.stream}@{e.version}"


def effect_id(e: Event) -> str:
    return f"{e.payload['service']}:{e.stream}@{e.version}"


def open_effects(store: EventStore, oid: str) -> list[str]:
    """The ids of the upstream calls on this object that may have happened (ADR-0074 §2)."""
    return [i for i, last in _upstream_calls(store, oid) if last in OPEN]


def waiting_effects(store: EventStore, oid: str) -> list[str]:
    """The ids of the upstream calls on this object that wait for an earlier one, oldest first."""
    return [i for i, last in _upstream_calls(store, oid) if last == WAITING]


def unsent_effects(store: EventStore, oid: str) -> list[str]:
    """The ids of the upstream calls on this object that were allowed, and neither sent nor marked as waiting."""
    return [i for i, last in _upstream_calls(store, oid) if last is None]


def _upstream_calls(store: EventStore, oid: str) -> list[tuple[str, str | None]]:
    ids = [effect_id(e) for e in store.read(oid) if e.type == "EffectRequested"
           and str(e.payload.get("service") or "").startswith(UPSTREAM)]
    return [(i, evs[-1].type if (evs := store.read(EFFECT_PREFIX + i)) else None) for i in ids]


def unsettled_elsewhere(d: Any, store: EventStore, reads: set[tuple[str, str]], oid: str, *,
                        unsent: bool = True) -> list[tuple[str, str]]:
    """The upstream calls that may still change what a decision about `oid` reads of other objects:
    (effect id, object), for each that is not settled, one not marked as sent yet included (`unsent`;
    not for a process that sends none). A call counts if the decision looked at its object, or lists a link's referrers and the call or its
    reply may add or move one: one that moved an object out of the list may not have happened."""
    unsettled = {WAITING, *OPEN, *([None] if unsent else [])}
    out = [(i, o) for kind, o in sorted(reads) if kind == "object" and o != oid
           for i, last in _upstream_calls(store, o) if last in unsettled]
    links = {name for kind, name in reads if kind == "link"}

    def may_link(a: Any, creates: bool = True) -> bool:
        return any(a.object_type == d.links[n].from_
                   and (creates and a.creates is not None or any({n, f"target.{n}"} & set(e.set or {}) for e in a.effects)) for n in links)
    movers = {(e.call, e.reply) for a in d.actions.values() if links and may_link(a, creates=False)
              for e in a.effects if (e.call or "").startswith(UPSTREAM)}
    # the objects that make calls, if any reply can link: most declarations have none, and nothing is listed then
    linking = {n for n, a in d.actions.items() if links and may_link(a) and KERNEL in {getattr(r, "role", r) for r in a.actor}}
    callers = {a.object_type for a in d.actions.values() if any((e.call or "").startswith(UPSTREAM) for e in a.effects)}
    for o in [o for t in sorted(callers if linking or movers else ()) for o in store.streams_of(t)]:
        if o != oid:
            calls = [e for e in store.read(o) if e.type == "EffectRequested" 
                     and (e.payload["reply"] in linking or (e.payload["service"], e.payload["reply"]) in movers)]
            last = dict(_upstream_calls(store, o)) if calls else {}
            out += [(i, o) for e in calls if last.get(i := effect_id(e), "") in unsettled and (i, o) not in out]
    return out


HANDOFF_STATUS = {"HandoffDelivered": "ok", "HandoffDenied": "denied", "HandoffFailed": "failed"}


class Outbox:
    """The domain's outbox (step 12): handoffs (ADR-0024) and kernel-service calls (ADR-0028).
    Each entry gets one resolution, in its own stream, so nothing is sent twice and the sender's
    objects never change version because of it. An upstream call is marked there before it is sent,
    and may be unknown before it is settled (ADR-0074 §2)."""

    def __init__(self, ex: Execution):
        self.ex = ex

    def pending(self, kind: str | None = "handoff") -> list[Pending]:
        store = self.ex.store
        out = []
        for stream in store.streams():
            if stream.startswith((RESOLUTION_PREFIX, EFFECT_PREFIX)):
                continue
            for e in store.read(stream):
                if e.kind != "outbox":
                    continue
                p = pending_of(e)
                if (kind is None or p.kind == kind) and store.version(p.stream) == 0:
                    out.append(p)
        return out

    def followed(self, target: str, before: int = 0) -> list[dict[str, Any]]:
        """What the events on `target` after `before` set off: each kernel call with its reply,
        and each handoff, then, on another stream (an object a reply created), what that reply
        set off in turn. One summary for `toprope-run`'s `then` and the regeneration check."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def walk(events: list[Event]) -> None:
            for e in events:
                if e.type == "EffectRequested":
                    eid = effect_id(e)
                    if eid in seen:
                        continue
                    seen.add(eid)
                    entry = self._effect_entry(e, eid)
                    out.append(entry)
                    obj = entry.get("object")
                    if obj and obj != e.stream:      # the reply acted on another stream
                        walk([x for x in self.ex.store.read(obj) if x.causation == eid])
                elif e.type == "HandoffRequested":
                    out.append(self._handoff_entry(e))
        walk(self.ex.store.read(target)[before:])
        return out

    def _effect_entry(self, e: Event, eid: str) -> dict[str, Any]:
        res = self.resolution(eid, "effect")
        entry: dict[str, Any] = {"kernel": e.payload["service"], "reply": e.payload["reply"],
                                 "resolution": res.type if res else None,
                                 "reply_status": res.payload.get("status") if res else None}
        if res is None:
            entry["status"] = "pending"
            return entry
        result = res.payload.get("result") or {}
        reply = self.ex.d.actions.get(e.payload["reply"])
        # the service's own failure first: a failed call still replies (ADR-0028)
        entry["status"] = "failed" if result.get("ok") is False else res.payload.get("status") or res.type
        if res.type == WAITING:
            entry["status"] = "pending"
            return entry
        if res.type in OPEN:
            entry["status"] = "unknown"
        if entry["status"] == "ok":               # a refused reply made nothing
            entry["object"] = result.get("id") if reply is not None and reply.creates else res.payload.get("object")
        if result.get("error") or res.payload.get("reason"):
            entry["error"] = result.get("error") or res.payload.get("reason")
        return entry

    def _handoff_entry(self, e: Event) -> dict[str, Any]:
        res = self.resolution(handoff_id(e), "handoff")
        to = e.payload.get("to") or {}
        h = {"handoff": e.payload.get("handoff"), "to": f"{to.get('domain')}.{to.get('action')}",
             "status": HANDOFF_STATUS.get(res.type, res.type) if res else "pending"}
        if h["status"] == "ok":
            h["object"] = e.payload.get("target")
        elif res is not None and (res.payload.get("reason") or res.payload.get("error")):
            h["error"] = res.payload.get("reason") or res.payload.get("error")
        return h

    def resolution(self, oid: str, kind: str = "handoff") -> Event | None:
        """The entry's last event: how it was resolved, or that it was sent or is unknown."""
        evs = self.ex.store.read(Pending(oid, None, kind).stream)   # type: ignore[arg-type]
        return evs[-1] if evs else None

    def process(self, p: Pending, transport: HandoffTransport | None, services: Any) -> tuple[dict[str, Any] | None, list[Event]]:
        """Send one entry if its channel is configured and it is still unresolved. Returns its
        report entry (None if not sent) and the events a kernel reply produced in this domain,
        whose own outbox entries come next."""
        last = self.resolution(p.id, p.kind)
        if last is not None and last.type != WAITING:
            return None, []
        if p.kind == "handoff":
            return (self._handoff(p, transport), []) if transport is not None else (None, [])
        if services is None:
            return None, []
        self._follow: list[Event] = []
        rep = self._effect(p, services)
        return rep, self._follow

    def dispatch(self, transport: HandoffTransport | None = None, services: Any = None) -> list[dict[str, Any]]:
        """Send every pending entry once: handoffs through `transport`, kernel calls through
        `services`. An entry whose channel is missing stays pending. Returns what happened."""
        report = []
        for p in self.pending(kind=None):
            if p.kind == "handoff" and transport is not None:
                report.append(self._handoff(p, transport))
            elif p.kind == "effect" and services is not None:
                report.append(self._effect(p, services))
        return report

    def _handoff(self, p: Pending, transport: HandoffTransport) -> dict[str, Any]:
        pl = p.event.payload
        if pl.get("error"):
            return self._resolve(p, "HandoffFailed", {"code": "mapping-error", "reason": pl["error"]})
        try:
            o = transport.deliver(pl["to"]["domain"], f"{self.ex.d.domain}.{pl['handoff']}", pl["to"]["action"],
                                  pl["target"], pl["params"], p.id, pl.get("origin"))
        except Exception as e:   # the receiver is unreachable: stays pending, retried later
            return {"id": p.id, "result": "pending", "reason": f"{type(e).__name__}: {e}"}
        detail = {"status": o.status, "code": o.code, "reason": o.reason}
        if o.held or (o.status == "rejected" and o.code in TRANSIENT):    # held: not decided yet (ADR-0074 §2)
            return {"id": p.id, "result": "pending", "reason": o.reason}
        etype = {"ok": "HandoffDelivered", "denied": "HandoffDenied"}.get(o.status, "HandoffFailed")
        return self._resolve(p, etype, detail)

    def _effect(self, p: Pending, services: Any) -> dict[str, Any]:
        from ..kernel import service
        pl = p.event.payload
        svc = service(pl["service"])
        if svc is None:      # an upstream tool, but no proxy registered it: stays pending
            return {"id": p.id, "result": "pending",
                    "reason": fixed(f"no service {pl['service']} in this process",
                                    "run it where `toprope-proxy` registers that upstream tool")}
        from ..kernel.services import NoAnswer, NotSent, Unconfirmed
        upstream = pl["service"].startswith(UPSTREAM)
        read, self.ex.readings = self.ex.readings, {}     # for this call only: a later one is read anew
        call = {"service": pl["service"], "reply": pl["reply"], "inputs": pl.get("inputs") or {}}
        if upstream and not self.ex.hold(p.event.stream):        # until the call ends: another one is on this object
            self.leave_waiting([p])
            return {"id": p.id, "result": "pending", "reason": fixed(
                f"another call on {p.event.stream} is still running", "`toprope-proxy --resolve` sends this one after it")}
        if upstream and not pl.get("error"):
            held = [e for e in open_effects(self.ex.store, p.event.stream) if e not in self.ex._settling]
            for w in waiting_effects(self.ex.store, p.event.stream):       # the calls that wait keep their order
                if w == p.id:
                    break
                held.append(w)
            if held:                          # an action's second call waits for its first
                if self.resolution(p.id, "effect") is None:
                    self._add(p, WAITING, {**call, "for": held[0]})
                return {"id": p.id, "result": "pending",
                        "reason": fixed(f"{held[0]} on {p.event.stream} is not settled",
                                        "settle it with `toprope-proxy --resolve`, which then sends this one")}
            last = self.resolution(p.id, "effect")
            if p.id in self.ex._stale or (               # it waited, too long
                    last is not None and self.ex._moved_since(p.event.stream, p.event.version)):
                self.ex._stale.discard(p.id)
                return self.settle(p, svc.failure(fixed(f"{p.event.stream} moved on while the call waited; nothing was sent",
                                                        "take the action again, if it still applies")))
            try:
                keep, why = self.ex.before_send(p, read) if self.ex.before_send is not None else (None, None)
            except NotSent as e:
                if last is None:
                    self._add(p, WAITING, {**call, "for": None})
                return {"id": p.id, "result": "pending",
                        "reason": fixed(str(e), "once it can be read, the next look sends the call; or a person drops it "
                                        f"with `toprope-proxy --resolve-unknown {p.id} --happened no`")}
            if why is not None:               # not sent: a read-back could not tell what it did
                return self.settle(p, svc.failure(why), how=keep)
            if not self._mark_sent(p, {**call, **(keep or {})}):  # someone else sent it: theirs to settle
                return {"id": p.id, "result": "pending",
                        "reason": fixed(f"{p.id} was already sent", "wait for its outcome")}
        try:
            result = (svc.failure(fixed(f"mapping-error: {pl['error']}", "fix the call's `with` mapping in the declaration"))
                      if pl.get("error")
                      else services.call(pl["service"], pl["inputs"], caller=p.event.actor))
        except Unconfirmed as e:              # a screen: only a read-back says what the run did
            self._resolve(p, "EffectUnknown", {**call, "status": "unknown", "code": "unconfirmed", "ended": e.ended,
                                               "reason": str(e)})
            if self.ex.read_back is not None:
                self.ex.read_back(self, p)
            now = self.resolution(p.id, "effect")
            return {"id": p.id, "result": now.type, **{k: now.payload.get(k) for k in ("status", "code", "reason")}}
        except NoAnswer as e:                 # it may have acted: never sent again by itself (ADR-0062 §3)
            out = self._resolve(p, "EffectUnknown", {**call, "status": "unknown", "code": "unknown", "reason": str(e)})
            if not upstream or self.ex.read_back is None:
                return out
            self.ex.read_back(self, p)        # the server may show already that it acted
            now = self.resolution(p.id, "effect")
            return {"id": p.id, "result": now.type, **{k: now.payload.get(k) for k in ("status", "code", "reason")}}
        return self.settle(p, result)

    def _mark_sent(self, p: Pending, call: dict[str, Any]) -> bool:
        try:
            self._add(p, "EffectSent", call, {None, WAITING})
        except ConcurrencyError:
            return False
        return True

    def _add(self, p: Pending, etype: str, detail: dict[str, Any], after: Any = (None,), actor: Any = None) -> None:
        """Append to the entry's stream, if its last event is one of `after` (None: it has none)."""
        so_far = self.ex.store.read(p.stream)
        last = so_far[-1].type if so_far else None
        if last not in after:
            raise ConcurrencyError(f"{p.stream} is at {last}")
        self.ex.store.append(p.stream, len(so_far), [self._event(p, etype, detail, actor)])

    def send_waiting(self, oid: str | None = None) -> list[dict[str, Any]]:
        """Send each call that waited (on `oid`, or any object), if it can be sent now. A `reason`
        says why one still waits."""
        report = []
        for stream in self.ex.store.streams():
            if not stream.startswith(EFFECT_PREFIX):
                continue
            last = self.ex.store.read(stream)[-1]
            if last.type != WAITING or oid not in (None, last.payload["object"]):
                continue
            p = self.entry(last)
            rep = self.ex._dispatch_events([p.event])
            if rep:
                report.append({"effect": p.id, "object": p.event.stream, "result": self.resolution(p.id, "effect").type,
                               **({"reason": rep[0]["reason"]} if rep[0]["result"] == "pending" else {})})
        return report

    def never_sent(self) -> list[str]:
        """Settle each upstream call that was allowed, but whose process stopped before it sent it, as
        one that did not happen: a call is marked before it is sent, so that is known. It is not sent
        now, since the system may have moved on. A call from before the store's first such mark may be
        an older version's, which left none: it may have happened, so it becomes unknown instead. A call
        whose object is held is on its way to be sent, and is left alone."""
        gone = [p for p in self.pending("effect") if p.event.payload["service"].startswith(UPSTREAM)]
        marks = [e.at for s in (self.ex.store.streams() if gone else ()) if s.startswith(EFFECT_PREFIX)
                 for e in self.ex.store.read(s) if e.type == "EffectSent"]
        settled = []
        for p in gone:
            with self.ex.frame():
                if not self.ex.hold(p.event.stream) or self.resolution(p.id, "effect") is not None:
                    continue                      # another process has it, or had it by now
                pl = p.event.payload
                if marks and min(marks) <= p.event.at:
                    self.settle(p, {"ok": False, "error": fixed(
                        "the proxy stopped before it sent this call", "take the action again with a new key, if it still applies")})
                    settled.append(p.id)
                else:
                    self._add(p, "EffectUnknown", {"service": pl["service"], "reply": pl["reply"], "inputs": pl.get("inputs") or {},
                                                   "status": "unknown", "code": "unknown", "reason": fixed(
                                                       "nothing says whether it was sent", f"check {p.event.stream} on the server")})
        return settled

    def leave_waiting(self, entries: list[Pending]) -> None:
        """Mark upstream calls that are not sent now, and not lost: the next look sends them."""
        for p in entries:
            pl = p.event.payload
            if p.kind == "effect" and pl["service"].startswith(UPSTREAM) and self.resolution(p.id, "effect") is None:
                self._add(p, WAITING, {"service": pl["service"], "reply": pl["reply"], "inputs": pl.get("inputs") or {}, "for": None})

    def entry(self, e: Event) -> Pending:
        """The outbox entry an event in an effect's stream belongs to."""
        eid = e.stream[len(EFFECT_PREFIX):]
        return pending_of(next(x for x in self.ex.store.read(e.payload["object"])
                               if x.type == "EffectRequested" and effect_id(x) == eid))

    def settle(self, p: Pending, result: dict[str, Any], *, reopen: bool = False, close: bool = False,
               actor: Any = None, how: dict[str, Any] | None = None) -> dict[str, Any]:
        """Record a call's result and run its reply. An upstream call that happened, but whose
        reply the domain refused, stays open: the server changed and the gate did not record it.

        `reopen` settles a call left open earlier, under the lock its caller holds: a reply already
        applied stands, with the result it was applied with, whatever is claimed now. `close` (a
        person's decision) ends it even if the reply is refused. `how` is added to the record."""
        pl, how = p.event.payload, how or {}
        upstream, key, o = pl["service"].startswith(UPSTREAM), None, None
        done = self.applied(p) if reopen else []
        if done:
            result = (self.resolution(p.id, "effect").payload.get("result") or result)
            o = Outcome("ok", "already-applied", events=tuple(done))
            self.ex._settling.add(p.id)
            try:
                self.ex._after(o)             # what it sets off is keyed, so nothing runs twice
            finally:
                self.ex._settling.discard(p.id)
        else:
            if upstream:
                try:
                    self._add(p, "EffectAnswered", {"service": pl["service"], "reply": pl["reply"], "result": result,
                                                    "inputs": pl.get("inputs") or {}, **how}, {None, WAITING, *OPEN}, actor)
                except ConcurrencyError:      # another process settled it: its record stands
                    return self._resolve(p, "EffectAnswered", {})
            if reopen:                        # what an earlier try stored (a refusal, a dead claim) is no answer now
                key = f"{p.id}#{self.ex.store.version(p.stream)}"
            o = self._reply(p, result, key)
        call = {"service": pl["service"], "reply": pl["reply"], "result": result}
        self._follow = list(o.events) if o is not None and not done else []
        passing = o is not None and o.status == "rejected" and o.code in TRANSIENT
        if passing and not upstream:
            return {"id": p.id, "result": "pending", "reason": o.reason}
        said = ({"status": "skipped", "code": None, "reason": result.get("error") or None} if o is None else
                {"status": o.status, "code": o.code, "reason": o.reason})
        if o is None and result["ok"]:
            said["reason"] = fixed(f"there is no `id` for the object {pl['reply']} creates",
                                   "name the answer's `id` in the binding's `result`")
        refused = result["ok"] and (o is None or not (o.ok or o.code == "late-reply"))
        if upstream and not close and (refused or passing):
            return self._resolve(p, "EffectUnknown", {**call, "inputs": pl.get("inputs") or {}, "status": "unknown",
                                                      "code": "reply-refused", "reason": said["reason"], **how})
        etype = "EffectSucceeded" if result["ok"] and (o is not None or upstream) else "EffectFailed"
        return self._resolve(p, etype, {**call, **said, **how}, actor)

    def applied(self, p: Pending) -> list[Event]:
        """The events this call's reply left, if it was applied: the process may have died after it
        and before the outcome was written."""
        reply = self.ex.d.actions.get(p.event.payload["reply"])
        streams = [p.event.stream, *(self.ex.store.streams_of(reply.creates) if reply and reply.creates else [])]
        for s in streams:
            left = [e for e in self.ex.store.read(s) if e.causation == p.id]
            if any(e.kind == "domain" for e in left):
                return left
        return []

    def _reply(self, p: Pending, result: dict[str, Any], key: str | None) -> Outcome | None:
        """Run the call's reply action with its result; None when there is nothing to do."""
        name = p.event.payload["reply"]
        reply = self.ex.d.actions.get(name)
        if reply is None:                     # a later version of the declaration dropped it
            return Outcome("rejected", "unknown-action", fixed(
                f"the declaration no longer has the reply {name}",
                f"bring {name} back, or let a person end the call with `--resolve-unknown {p.id} --happened yes|no`"))
        if p.event.payload["service"].startswith(UPSTREAM) and not result["ok"] and "ok" not in reply.params:
            return None                       # it could not tell this from a call that worked
        params = {k: result[k] for k in reply.params if k in result}
        # A creating reply (ADR-0029) makes the object the service named; nothing to make on
        # failure, and an object that already exists (the same commit again) is not an error.
        if reply.creates is not None:
            if not result["ok"] or not result.get("id"):
                return None
            found = self.ex.lookup(result["id"])
            if found is not None and found[0] == reply.creates:
                return Outcome("ok", "unchanged")
        target = p.event.stream if reply.creates is None else result["id"]
        held = self.ex.hold(target)           # an object it creates may get a call of its own, sent after this one's
        out = self.ex.receive_kernel_reply(p.id, name, target, params,
                                           p.event.version if reply.creates is None else None, key)
        if not held:
            self.leave_waiting([pending_of(e) for e in out.events if e.kind == "outbox"])
        return out

    def _event(self, p: Pending, etype: str, detail: dict[str, Any], actor: Any = None) -> Event:
        e = p.event
        head = ({"handoff": e.payload["handoff"], "to": e.payload["to"], "target": e.payload["target"]}
                if p.kind == "handoff" else {})
        return Event(etype, p.stream, e.aggregate, at=self.ex.clock(), actor=actor, kind="handoff",
                     payload={**head, "object": e.stream, **detail},
                     domain_version=self.ex.d.version, causation=p.id)

    def _resolve(self, p: Pending, etype: str, detail: dict[str, Any], actor: Any = None) -> dict[str, Any]:
        store = self.ex.store
        so_far = store.read(p.stream)
        try:
            if so_far and so_far[-1].type not in OPEN:
                raise ConcurrencyError(f"{p.stream} is already resolved")
            store.append(p.stream, len(so_far), [self._event(p, etype, detail, actor)])
        except ConcurrencyError:
            # Another dispatcher resolved it first: its record stands, and is what we report.
            stored = store.read(p.stream)
            if stored:
                etype = stored[-1].type
                detail = {k: stored[-1].payload.get(k) for k in ("status", "code", "reason") if k in stored[-1].payload}
        return {"id": p.id, "result": etype, **detail}


__all__ = ["EFFECT_PREFIX", "OPEN", "HandoffTransport", "LocalTransport", "Outbox", "Pending", "effect_id", "handoff_id",
           "open_effects", "waiting_effects"]
