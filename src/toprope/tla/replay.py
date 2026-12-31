"""Replay a TLC counterexample on the interpreter and judge it (ADR-0043, Decision 3).

TLC prints a violated invariant's trace as states; the exported module's `last` variable names
each step: `<<action, role, instance id, <<<<param, tagged value>>, ...>>>>`. The steps are taken
again, in order, on the model level (`ModelSurface`) from the same fixtures, by the same actors.

- Every step but the last is `ok` and the last is `invariant-guard` for the same invariant: the
  counterexample is **reproduced**. If the harness also reports that invariant broken, it is
  the declaration's break, already reported (`known`); otherwise a **harness gap**.
- Anything else: a **model mismatch**. The exporter, or the interpreter, does not mean what the
  declaration says.

In the joint model (ADR-0060 §3) a trace holds operation moves too (`<<"op", name, "start" | "step"
| "resume", ...>>`). It is replayed with the explorer's own moves on the interpreter: each step
must be one the explorer can take from the replayed state, with the same outcome, and only the
last state may break an invariant, the same one. Then it is reproduced.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from ..decl.models import Domain
from ..errors import fixed
from ..semantics.interpreter import guarded_by

KNOWN, GAP, MISMATCH = "known", "harness gap", "model mismatch"
START = "broken at the start"     # the world as declared already breaks it: no step to replay


@dataclass
class Step:
    action: str
    role: str
    target: str
    params: dict[str, Any]
    kind: str = "action"            # action | start | step | resume (an operation's) | reaction | timer
    op: str | None = None
    outcome: str | None = None      # an operation step's: written, stopped, refused, failed; an approval's: pending


# -- reading TLC's trace -----------------------------------------------------------------------
_TOKEN = re.compile(r'\s*(<<|>>|,|"(?:[^"\\]|\\.)*"|-?\d+|TRUE|FALSE)')


def parse_value(text: str) -> Any:
    """A TLA+ value made of sequences, strings, integers and booleans, as TLC prints it."""
    pos, out = 0, []

    def token() -> str:
        nonlocal pos
        m = _TOKEN.match(text, pos)
        if not m:
            raise ValueError(fixed(f"cannot read TLC value at {text[pos:pos + 40]!r}",
                                   "give the trace as TLC prints it, one state per value"))
        pos = m.end()
        return m.group(1)

    def value(tok: str) -> Any:
        if tok == "<<":
            items: list[Any] = []
            tok = token()
            while tok != ">>":
                items.append(value(tok))
                tok = token()
                if tok == ",":
                    tok = token()
            return tuple(items)
        if tok.startswith('"'):
            return bytes(tok[1:-1], "utf-8").decode("unicode_escape")
        if tok in ("TRUE", "FALSE"):
            return tok == "TRUE"
        return int(tok)

    out.append(value(token()))
    if text[pos:].strip():
        raise ValueError(fixed(f"trailing text after a TLC value: {text[pos:pos + 40]!r}",
                               "give the trace as TLC prints it, one state per value"))
    return out[0]


def _untag(v: Any) -> Any:
    tag = v[0]
    if tag == "n":
        return None
    if tag == "s":
        s = v[1]
        return bytes.fromhex(s[2:]).decode() if s.startswith("u:") else s
    if tag in ("i", "b"):
        return v[1]
    if tag == "l":
        return [_untag(x) for x in v[1]]
    raise ValueError(fixed(f"a param value TLC cannot hold: {v!r}",
                           "replay only traces of Toprope's own TLA export, whose params it can hold"))


def _given(params: Any) -> dict[str, Any]:
    """The params a step gave: one left out is null in the trace."""
    return {k: _untag(v) for k, v in params if v[0] != "n"}


def parse_trace(tlc_output: str) -> tuple[str | None, list[Step]]:
    """The violated invariant (its TLA+ operator name) and the steps of TLC's trace."""
    m = re.search(r"Invariant (\S+) is violated", tlc_output)
    inv = m.group(1) if m else None
    steps: list[Step] = []
    for block in re.split(r"\n(?=State \d+:)", tlc_output):
        if not block.startswith("State "):
            continue
        lm = re.search(r"/\\ last = (.*?)(?=\n/\\ |\n\n|\Z)", block, re.DOTALL)
        if not lm:
            continue
        last = parse_value(" ".join(lm.group(1).split()))
        if last == ("init",):
            continue
        if last[0] in ("reaction", "timer"):        # delivered or fired by the system (ADR-0061 §2)
            kind, xid, target, outcome = last
            steps.append(Step(xid, "system", target, {}, kind, xid, outcome))
            continue
        if last[0] == "op":
            _, op, kind, *rest = last
            if kind == "start":
                role, params = rest
                steps.append(Step(op, role, "-", _given(params), "start", op))
            elif kind == "step":
                _k, outcome, action, target = rest
                steps.append(Step(action, "system", target, {}, "step", op, outcome))
            else:
                steps.append(Step(op, "system", "-", {}, "resume", op))
            continue
        action, role, target, params, *outcome = last
        steps.append(Step(action, role, target, _given(params), outcome=outcome[0] if outcome else None))
    return inv, steps


# -- replaying ---------------------------------------------------------------------------------
def replay(d: Domain, steps: list[Step]) -> list[dict[str, Any]]:
    """Take the steps on the model level, from the fixtures; return each outcome."""
    from ..harness.run import NOW
    from ..harness.surfaces import ModelSurface
    from . import model_actors
    actors = model_actors(d)
    s = ModelSurface(d, lambda: NOW)
    for fx in d.world.fixtures:
        for obj, data in fx.items():
            s.seed(obj, copy.deepcopy(data))
    out = []
    for k, st in enumerate(steps):
        o = s.do(actors[st.role], st.action, st.target, dict(st.params), f"tla{k}")
        out.append({"action": st.action, "role": st.role, "target": st.target, "params": st.params,
                    "status": o.get("status"), "code": o.get("code"), "reason": o.get("reason")})
    return out


def _same(move: dict[str, Any], st: Step) -> bool:
    """Is the explorer's move the trace's step?"""
    if st.kind == "start":
        return move.get("outcome") == "started" and move.get("operation") == st.op and move.get("params") == st.params
    if st.kind in ("reaction", "timer"):
        done = "delivered" if st.kind == "reaction" else "fired"
        o = move.get("outcome")
        return (move.get(st.kind) == st.op and str(move.get("target")) == st.target
                and (o if o == done else "refused") == st.outcome)
    if st.kind == "resume":
        return move.get("outcome") == "resumed" and move.get("operation") == st.op
    if st.kind == "step":
        o = move.get("outcome")
        o = o if o in ("written", "stopped", "failed") else "refused"
        return (move.get("operation") == st.op and move.get("step") is not None and move.get("action") == st.action
                and ("?" if move.get("target") is None else str(move["target"])) == st.target and o == st.outcome)
    return False


def replay_joint(d: Domain, inv: Any, steps: list[Step]) -> dict[str, Any]:
    """Take the trace's steps with the explorer's moves, from the fixtures, on the interpreter."""
    import copy as _copy
    from dataclasses import replace

    import json

    from ..harness.joint import Joint, Run, State, _freeze
    from ..harness.run import Harness
    from ..tla import model_actors
    h = Harness(d, levels=("model",))
    j = Joint(h)
    j.actors = actors = model_actors(d)
    objects = {data["id"]: (obj, _copy.deepcopy(data)) for obj, data in h.world.fixtures}
    state = State(_freeze(objects), tuple((n, Run()) for n in sorted(d.operations)))
    _, state = j.broken(state)
    out: list[dict[str, Any]] = []
    for k, st in enumerate(steps):
        row = {"action": st.action, "role": st.role, "target": st.target, "params": st.params,
               "kind": st.kind, "outcome": st.outcome}
        if st.kind == "action":
            o, after = j._do(state, actors[st.role], st.action, st.target, dict(st.params), f"tla{k}", st.action)
            row.update(status=o.get("status"), code=o.get("code"), reason=o.get("reason"))
            # Queue what the change triggers and re-arm timers, as the explorer's own move does.
            nxt = j._after_move(state, replace(state, objects=_freeze(after))) if o.get("status") == "ok" and not st.outcome else None
            if (k + 1 == len(steps) or st.outcome) and o.get("code") == "invariant-guard":
                stops = j.past_guard(state, actors[st.role], st.action, st.target, dict(st.params))
                if inv.id in stops:                # the gate's guard stops it
                    return {"reproduced": True, "invariant": inv.id, "steps": [*out, row]}
                if st.outcome and stops:           # an approval that another invariant's guard stops first
                    return {"reproduced": True, "invariant": stops[0], "steps": [*out, row]}
            # An approval. One the guard refuses now can be given later, when the step that needs it is taken.
            if st.outcome and o.get("status") == "pending" or st.outcome and o.get("code") == "invariant-guard":
                nxt = j._approved(state, st.target, st.action, st.role, st.params)
            elif nxt is not None:
                nxt = j._reset_approvals(state, nxt, st.target)
        else:
            if st.kind == "start":            # with the trace's own params: the explorer tries fewer values
                run = Run("running", 0, 0, json.dumps(st.params, sort_keys=True))
                nxt = j._with_run(state, st.op, run) if state.run(st.op).status == "idle" else None
            else:
                moves = j.moves(state)
                nxt = next((n for mv, n in moves if _same(mv, st)), None)
                if nxt is None and k + 1 == len(steps) and inv.scope == "aggregate" and any(
                        _same({**mv, "outcome": st.outcome}, st) for mv, _ in moves
                        if inv.id in mv.get("guard", ())):                          # the gate's guard stops it
                    row.update(status="rejected", code="invariant-guard", reason=inv.reason)
                    return {"reproduced": True, "invariant": inv.id, "steps": [*out, row]}
            row.update(status="ok" if nxt is not None else "not a move", code=None, reason=None)
        out.append(row)
        if nxt is None:
            return {"verdict": MISMATCH, "reproduced": False, "invariant": inv.id, "steps": out,
                    "why": f"step {k + 1} ({st.kind} {st.action} on {st.target}) is not a move the interpreter "
                           "takes from the replayed state"}
        broken, state = j.broken(nxt)
        if broken is not None and (k + 1 < len(steps) or broken != inv.id):
            return {"verdict": MISMATCH, "reproduced": False, "invariant": inv.id, "steps": out,
                    "why": f"after step {k + 1} the interpreter breaks {broken}"}
        if broken is None and k + 1 == len(steps):
            return {"verdict": MISMATCH, "reproduced": False, "invariant": inv.id, "steps": out,
                    "why": f"after the last step the interpreter does not break {inv.id}"}
    return {"reproduced": True, "invariant": inv.id, "steps": out}


def judge(d: Domain, invariant_op: str | None, steps: list[Step], harness_broken: set[str]) -> dict[str, Any]:
    """The verdict on one counterexample. `harness_broken` holds the invariant ids the harness
    reports broken for this declaration."""
    inv = next((i for i in d.invariants if invariant_op == "Inv_" + re.sub(r"[^A-Za-z0-9]", "_", i.id)), None)
    if inv is not None and not steps:          # TLC's first state: the fixtures themselves
        objects = broken_at_start(d, inv)
        if objects:
            return {"verdict": START, "reproduced": True, "invariant": inv.id, "steps": [], "objects": objects,
                    "why": f"{', '.join(objects)} already break{'s' if len(objects) == 1 else ''} {inv.id} in the "
                           "world as declared"}
        return {"verdict": MISMATCH, "reproduced": False, "invariant": inv.id,
                "why": f"TLC finds {inv.id} broken at the start, and the interpreter does not"}
    if inv is None or not steps:
        return {"verdict": MISMATCH, "reproduced": False, "invariant": invariant_op,
                "why": "no invariant or no step to replay" if inv is None or not steps else ""}
    from ..harness.joint import is_joint
    if is_joint(d):
        r = replay_joint(d, inv, steps)
        if r["reproduced"]:
            r["verdict"] = KNOWN if r["invariant"] in harness_broken else GAP
        return r
    outcomes = replay(d, steps)
    # The gate asks the guard before the approvals: a flow of approvals ends at the first one.
    stop = next((k for k, (o, st) in enumerate(zip(outcomes, steps)) if st.outcome and o["code"] == "invariant-guard"), None)
    outcomes = outcomes if stop is None else outcomes[:stop + 1]
    *before, last = outcomes
    if stop is not None:                       # by who approves, it can be another invariant's guard
        inv = next((i for i in d.invariants if i.id == guarded_by(d, outcomes[-1]["reason"])), inv)
    reproduced = (all(o["status"] == (st.outcome or "ok") for o, st in zip(before, steps)) and last["code"] == "invariant-guard"
                  and guarded_by(d, last["reason"]) == inv.id)
    if not reproduced:
        bad = next((o for o in outcomes if o["status"] != "ok"), last)
        return {"verdict": MISMATCH, "reproduced": False, "invariant": inv.id, "steps": outcomes,
                "why": f"step {outcomes.index(bad) + 1} ({bad['action']} by {bad['role']} on {bad['target']}) "
                       f"gave {bad['status']} {bad['code'] or ''} on the interpreter"}
    return {"verdict": KNOWN if inv.id in harness_broken else GAP, "reproduced": True, "invariant": inv.id,
            "steps": outcomes}


def broken_at_start(d: Domain, inv: Any) -> list[str]:
    """The ids of the world's objects that break `inv` as declared, read by the interpreter."""
    from ..semantics.interpreter import Interpreter
    fixtures = [next(iter(fx.items())) for fx in d.world.fixtures]
    by_id = {data["id"]: (obj, data) for obj, data in fixtures}
    interp = Interpreter(d)
    interp.scan = lambda t: [(data["id"], data) for obj, data in fixtures if obj == t]
    return [data["id"] for obj, data in fixtures if obj == inv.on and any(
        i.id == inv.id for i in interp.violated_invariants(obj, data, by_id.get, scope=inv.scope))]


def harness_broken(d: Domain) -> set[str]:
    """The invariants the harness reports broken (cell tests, exploration), model level."""
    from ..harness import run_harness
    r = run_harness(d, levels=("model",), races=False)
    out = set()
    for f in r.findings:
        if f.kind == "invariant":
            det = f.detail
            inv = det.get("invariant") or ((det.get("observed") or {}).get("reason"))
            out.add(guarded_by(d, inv) or next((i.id for i in d.invariants if inv in (i.id, i.reason)), inv))
        elif f.kind == "exploration":
            out.add(f.detail.get("invariant"))
    return out


__all__ = ["GAP", "KNOWN", "MISMATCH", "Step", "harness_broken", "judge", "parse_trace", "parse_value", "replay"]
