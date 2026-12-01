"""A composition's members explored together, with their handoffs (ADR-0061 §3).

One state holds every member's own joint state (ADR-0060 §3) and the handoffs queued and not
yet delivered. A move is one of:
- a member's own move: an actor's action, an operation's step, a reaction delivered, a timer;
- delivering a queued handoff: the receiver's command, as `system` with the id
  `handoff:<sender>.<handoff>`, keyed by the handoff's id, as `Execution.receive_handoff` takes
  it. Any queued handoff may go next, so one can arrive late, and two in either order. A second
  delivery of the same handoff is not a move: its key returns the stored outcome.

A move whose command writes a handoff to the outbox queues it, if the composition wires it. The
findings, each with a shortest flow: a member's invariant broken, or a handoff the receiver
refuses (`handoff-refused`: the sender's command was admitted, so work was asked for and not
done). Bounded by depth and distinct states, never by time.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, replace
from typing import Any

from ..semantics.types import Actor
from .joint import MAX_STATES, Joint, Run, State, _freeze


@dataclass(frozen=True)
class Queued:
    id: str                 # <sender>.<handoff>#<n>: unique per handoff written
    sender: str
    handoff: str
    receiver: str
    action: str
    target: str
    params: str             # sorted JSON


@dataclass(frozen=True)
class Composed:
    members: tuple[tuple[str, State], ...]
    queue: tuple[Queued, ...] = ()
    sent: tuple[tuple[str, int], ...] = ()      # handoffs written so far, per <sender>.<handoff>

    def of(self, member: str) -> State:
        return dict(self.members)[member]

    def with_member(self, member: str, st: State) -> Composed:
        return replace(self, members=tuple((m, st if m == member else s) for m, s in self.members))


class HandoffExplorer:
    def __init__(self, c: Any):
        from .run import Harness
        self.c = c
        self.joints = {m: Joint(Harness(d, levels=("model",))) for m, d in sorted(c.domains.items())}
        self.wires = {(s, h): (r, a) for s, h, r, a in c.wires()}

    def start(self) -> Composed:
        members = []
        for m, j in self.joints.items():
            objects = {data["id"]: (obj, data) for obj, data in j.h.world.fixtures}
            members.append((m, State(_freeze(objects), tuple((n, Run()) for n in sorted(j.d.operations)))))
        return Composed(tuple(members))

    def _queue(self, cs: Composed, sender: str, payloads: list[dict[str, Any]]) -> Composed:
        sent = dict(cs.sent)
        queue = list(cs.queue)
        for pl in payloads:
            wire = self.wires.get((sender, pl["handoff"]))
            if wire is None or pl.get("error"):
                continue                    # not wired, or its mapping failed: never sent (ADR-0022)
            key = f"{sender}.{pl['handoff']}"
            sent[key] = sent.get(key, 0) + 1
            queue.append(Queued(f"{key}#{sent[key]}", sender, pl["handoff"], wire[0], wire[1], pl["target"],
                                json.dumps(pl.get("params") or {}, sort_keys=True)))
        return replace(cs, queue=tuple(queue), sent=tuple(sorted(sent.items())))

    def moves(self, cs: Composed) -> list[tuple[dict[str, Any], Composed, str | None]]:
        """(the move, the next state, the handoff refused by it or None)."""
        out = []
        for m, j in self.joints.items():
            for mv, nxt in j.moves(cs.of(m)):
                out.append(({**mv, "member": m}, self._queue(cs.with_member(m, nxt), m, mv.get("handoffs") or []), None))
        for q in cs.queue:
            j = self.joints[q.receiver]
            st = cs.of(q.receiver)
            actor = Actor(f"handoff:{q.sender}.{q.handoff}", "system", ("system",))
            o, after = j._do(st, actor, q.action, q.target, json.loads(q.params), q.id, f"handoff {q.id}")
            rest = replace(cs, queue=tuple(x for x in cs.queue if x != q))
            mv = {"member": q.receiver, "actor": f"handoff {q.sender}.{q.handoff}", "action": q.action,
                  "target": q.target, "handoff": f"{q.sender}.{q.handoff}",
                  "outcome": "delivered" if o.get("status") == "ok" else o.get("code") or o.get("status")}
            if o.get("status") != "ok":
                out.append((mv, rest, q.id))
                continue
            nxt = j._after_move(st, replace(st, objects=_freeze(after)))
            out.append((mv, self._queue(rest.with_member(q.receiver, nxt), q.receiver, j.outbox), None))
        return out

    def broken(self, cs: Composed) -> tuple[tuple[str, str] | None, Composed]:
        for m, j in self.joints.items():
            inv, st = j.broken(cs.of(m))
            if inv:
                return (m, inv), cs
            cs = cs.with_member(m, st)
        return None, cs

    def explore(self, depth: int, max_states: int = MAX_STATES) -> dict[str, Any]:
        start = self.start()
        found, start = self.broken(start)
        report: dict[str, Any] = {"mode": "composed", "depth": depth, "max_states": max_states, "states": 1,
                                  "complete": True, "counterexample": None}
        if found:
            report["counterexample"] = {"kind": "invariant", "member": found[0], "invariant": found[1], "steps": []}
            return report
        seen = {start}
        frontier = deque([(start, [])])
        while frontier:
            cs, path = frontier.popleft()
            if len(path) >= depth:
                report["complete"] = False if self.moves(cs) else report["complete"]
                continue
            for mv, nxt, refused in self.moves(cs):
                steps = path + [{k: v for k, v in mv.items() if k != "handoffs"}]
                if refused is not None:
                    report.update(states=len(seen) + 1, complete=False)
                    report["counterexample"] = {"kind": "handoff-refused", "member": mv["member"],
                                                "handoff": mv["handoff"], "steps": steps}
                    return report
                found, nxt = self.broken(nxt)
                if found:
                    report.update(states=len(seen) + 1, complete=False)
                    report["counterexample"] = {"kind": "invariant", "member": found[0], "invariant": found[1],
                                                "steps": steps}
                    return report
                if nxt in seen:
                    continue
                if len(seen) >= max_states:
                    from ..gaps import record
                    record("left-out", "explore:max-states")      # the explorer's own limit (ADR-0063 §1)
                    report.update(states=len(seen), complete=False)
                    return report
                seen.add(nxt)
                frontier.append((nxt, steps))
        report["states"] = len(seen)
        return report


def explore_handoffs(c: Any, *, depth: int = 5, max_states: int = MAX_STATES) -> dict[str, Any]:
    return HandoffExplorer(c).explore(depth, max_states)


def story(c: Any, flow: dict[str, Any]) -> str:
    """The counterexample in domain words, one sentence per move."""
    from .story import _did, _result
    lines = []
    for i, s in enumerate(flow.get("steps") or [], 1):
        d = c.domains[s["member"]]
        if s.get("handoff"):
            sender, _, name = s["handoff"].partition(".")
            lines.append(f"{i}. The {sender} domain's handoff {name} reaches {s['member']}, which asks to "
                         f"{_did(d, s['action'])} on {s['target']}, {_result(s['outcome'] if s['outcome'] != 'delivered' else 'ok')}.")
        else:
            who = s["actor"].split(" ", 1)[-1] if " " in s["actor"] else s["actor"]
            lines.append(f"{i}. In {s['member']}, {who} asks to {_did(d, s['action'])} on {s['target']}, "
                         f"{_result('ok' if s['outcome'] in ('ok', 'delivered', 'fired', 'written') else s['outcome'])}.")
    if flow.get("kind") == "handoff-refused":
        lines.append(f"So work {flow['handoff']} asked for was not done in {flow['member']}.")
    else:
        lines.append(f"Then {flow['member']}'s rule {flow.get('invariant')} would no longer hold.")
    return " ".join(lines)


__all__ = ["explore_handoffs", "story"]
