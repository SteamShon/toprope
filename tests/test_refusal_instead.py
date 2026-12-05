"""A precondition's refusal names another action that reaches the same state (item 3 round 3, PoC).

Before, every precondition refusal ended "change the object or the params first". When a step taken
by rule was refused because the change was too large, the way on was not to change the params but to
have a person approve it, through another action in the same cell of the matrix. The refusal did not
say so; the agent had to know the domain. Now it names that action and who may take it.
"""
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

DOMAIN = """
domain: changes
version: 1
roles: [analyst, lead]
objects:
  Change:
    description: A proposed budget change.
    properties:
      status: {enum: [proposed, approved, rejected]}
      step_pct: {type: integer}
actions:
  approve_by_rule:
    description: Approve a small change by rule.
    actor: [analyst]
    target: Change
    preconditions:
      - id: small-step
        check: target.step_pct <= 20
        reason: The change is larger than the auto step; a lead approves it.
    event: ApprovedByRule
  approve:
    description: A lead approves a change.
    actor: [lead]
    target: Change
    event: Approved
  reject:
    description: Reject a change.
    actor: [analyst, lead]
    target: Change
    event: Rejected
  note:
    description: Add a note.
    actor: [lead]
    target: Change
    preconditions:
      - id: open
        check: target.step_pct < 100
        reason: Notes only on open changes.
    event: Noted
  comment:
    description: Comment on a change.
    actor: [analyst]
    target: Change
    event: Commented
transitions:
  Change:
    field: status
    matrix:
      proposed: {approve_by_rule: approved, approve: approved, reject: rejected, note: proposed, comment: proposed}
      approved: {approve_by_rule: {deny: "Done."}, approve: {deny: "Done."}, reject: {deny: "Done."}, note: approved, comment: approved}
      rejected: {approve_by_rule: {deny: "Done."}, approve: {deny: "Done."}, reject: {deny: "Done."}, note: rejected, comment: rejected}
"""

ANA = Caller(Actor("ana", "person", ("analyst",)))


def _ex(tmp_path):
    (tmp_path / "changes.domain.yaml").write_text(DOMAIN)
    ex = Execution(load_domain(tmp_path / "changes.domain.yaml"), MemoryEventStore(),
                   StaticIdentity({"ana": ANA, "leo": Caller(Actor("leo", "person", ("lead",)))}))
    ex.seed("Change", {"id": "X-1", "status": "proposed", "step_pct": 40})
    ex.seed("Change", {"id": "X-2", "status": "proposed", "step_pct": 100})
    return ex


def test_a_refusal_names_the_action_that_reaches_the_same_state(tmp_path):
    out = _ex(tmp_path).submit("ana", "approve_by_rule", "X-1", idempotency_key="k1")
    assert out.code == "small-step", out
    assert out.reason.endswith("change the object or the params first, or have someone with the role lead "
                               "take `approve`, which also moves the Change to approved"), out.reason


def test_what_an_actor_can_do_names_it_too(tmp_path):
    why = _ex(tmp_path).action_options("X-1", ANA)["approve_by_rule"]
    assert why is not None and "take `approve`, which also moves the Change to approved" in why[1], why


def test_an_action_that_stays_in_its_state_names_nothing(tmp_path):
    # `note` keeps the Change where it is. `comment` does too, but that is no other way to what `note`
    # was for, so it is not named.
    out = _ex(tmp_path).submit("leo", "note", "X-2", idempotency_key="k2")
    assert out.code == "open", out
    assert out.reason.endswith("change the object or the params first"), out.reason
