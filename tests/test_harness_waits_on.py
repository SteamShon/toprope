"""Who can end a flow (gap 5, umbrella #335).

Before, the stuck check (#333) counted any allowed action as a way out, even one that leaves the
object where it is, and it skipped every type `system` may act on. A request only the client could
let go of (the lead cannot reject it) passed every check, as F4 did in a PoC. A single approver
who may also refuse is not flagged: someone can end it alone.
"""
import copy

import yaml

from toprope.decl import Domain
from toprope.harness import run_harness

BASE = yaml.safe_load("""
domain: requests
version: 1
roles: [client, lead]
objects:
  Request:
    description: A change that needs the client's agreement.
    properties:
      status: {enum: [open, approved, rejected]}
      agreed: {type: boolean}
      note: {type: string}
actions:
  agree:
    description: The client agrees.
    actor: [client]
    target: Request
    effects:
      - set: {target.agreed: true}
    event: Agreed
  comment:
    description: Anyone leaves a note.
    actor: [client, lead]
    target: Request
    params: {text: {type: string}}
    effects:
      - set: {target.note: params.text}
    event: Commented
  approve:
    description: The lead approves an agreed request.
    actor: [lead]
    target: Request
    preconditions:
      - {id: agreed, check: target.agreed == true, reason: The client has not agreed.}
    event: Approved
  reject:
    description: The lead rejects it.
    actor: [lead]
    target: Request
    event: Rejected
  observe:
    description: The host records what it read.
    actor: [system]
    target: Request
    event: Observed
transitions:
  Request:
    field: status
    matrix:
      open:     {agree: open, comment: open, approve: approved, reject: rejected, observe: open}
      approved: {agree: {deny: "Done."}, comment: {deny: "Done."}, approve: {deny: "Done."}, reject: {deny: "Done."}, observe: {deny: "Done."}}
      rejected: {agree: {deny: "Done."}, comment: {deny: "Done."}, approve: {deny: "Done."}, reject: {deny: "Done."}, observe: {deny: "Done."}}
world:
  fixtures:
    - Request: {id: R-1, status: open, agreed: false, note: ""}
""")


def _run(raw):
    return run_harness(Domain.model_validate(raw), levels=("model",), races=False)


def _without(*actions, agree_does_nothing=False):
    raw = copy.deepcopy(BASE)
    for a in actions:
        del raw["actions"][a]
        for row in raw["transitions"]["Request"]["matrix"].values():
            row.pop(a, None)
    if agree_does_nothing:
        raw["actions"]["agree"]["effects"] = [{"set": {"target.note": "'agreed'"}}]
    return raw


def test_when_the_lead_can_reject_nobody_holds_the_request():
    r = _run(BASE)
    assert not [w for w in r.warnings if w.kind in ("waits-on", "stuck")]


def test_when_it_needs_the_client_and_the_lead_and_neither_can_end_it_it_waits_on_both():
    r = _run(_without("reject"))
    (w,) = [w for w in r.warnings if w.kind == "waits-on"]
    assert w.case == "waits-on:Request.open"
    assert w.detail["roles"] == ["client", "lead"]
    assert w.detail["way"] == ["client agree", "lead approve"]
    assert "none of them can end it alone" in w.detail["reason"]
    assert "Fix: let one role end it alone" in w.detail["reason"]


def test_actions_that_keep_it_in_place_are_not_a_way_out():
    r = _run(_without("reject", agree_does_nothing=True))
    (w,) = [w for w in r.warnings if w.kind == "stuck"]
    assert w.case == "stuck:Request.open"
    assert "only actions that keep it in open" in w.detail["reason"]
