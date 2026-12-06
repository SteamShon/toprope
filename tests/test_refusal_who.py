"""A refusal whose check is about who acts says to ask someone else (item 3 round 4, PoC).

Before, every failed check ended "change the object or the params first". A check like
`target.proposed_by != actor.principal.id` is not met by other params: the step needs another
person. Agents got there from the reason text; the fix now says it.
"""
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

DOMAIN = """
domain: changes
version: 1
roles: [lead]
objects:
  Change:
    description: A proposed change.
    properties:
      status: {enum: [proposed, approved]}
      proposed_by: {type: string}
      amount: {type: integer}
actions:
  approve:
    description: Approve a change.
    actor: [lead]
    target: Change
    preconditions:
      - id: not-the-proposer
        check: target.proposed_by != actor.principal.id
        reason: Whoever proposed a change cannot approve it.
    event: Approved
  approve_small:
    description: Approve a small change, with a cap the approver states.
    actor: [lead]
    target: Change
    params:
      cap: {type: integer}
    preconditions:
      - id: own-cap
        check: target.amount <= params.cap and 'lead' in actor.roles and actor.id != 'leo'
        reason: Only another lead approves under a stated cap.
    event: ApprovedSmall
  amend:
    description: Change the amount.
    actor: [lead]
    target: Change
    params:
      amount: {type: integer}
    event: Amended
rules:
  second-pair-of-eyes:
    on: Change.approved
    requires: {check: target.proposed_by != actor.principal.id}
    reason: A second person approves.
transitions:
  Change:
    field: status
    matrix:
      proposed: {approve: approved, approve_small: approved, amend: proposed}
      approved: {approve: {deny: "Done."}, approve_small: {deny: "Done."}, amend: {deny: "Done."}}
"""


def _ex(tmp_path, domain=DOMAIN):
    (tmp_path / "changes.domain.yaml").write_text(domain)
    ex = Execution(load_domain(tmp_path / "changes.domain.yaml"), MemoryEventStore(),
                   StaticIdentity({"leo": Caller(Actor("leo", "person", ("lead",)))}))
    ex.seed("Change", {"id": "X-1", "status": "proposed", "proposed_by": "leo", "amount": 50})
    return ex


def test_a_check_about_who_acts_says_to_ask_someone_else(tmp_path):
    ex = _ex(tmp_path, DOMAIN.replace(RULE, ""))
    out = ex.submit("leo", "approve", "X-1", idempotency_key="k1")
    assert out.code == "not-the-proposer", out
    assert out.reason.endswith("; ask someone for whom it holds to take it"), out.reason
    assert "change the object or the params" not in out.reason, out.reason


def test_a_check_about_params_and_who_acts_says_both(tmp_path):
    out = _ex(tmp_path, DOMAIN.replace(RULE, "")).submit("leo", "approve_small", "X-1", {"cap": 10}, idempotency_key="k2")
    assert out.code == "own-cap", out
    assert out.reason.endswith("; change the params first, or ask someone for whom it holds to take it"), out.reason


def test_a_check_rule_about_who_acts_says_it_too(tmp_path):
    no_pre = DOMAIN.replace("""    preconditions:
      - id: not-the-proposer
        check: target.proposed_by != actor.principal.id
        reason: Whoever proposed a change cannot approve it.
""", "")
    out = _ex(tmp_path, no_pre).submit("leo", "approve", "X-1", idempotency_key="k3")
    assert out.code == "second-pair-of-eyes", out
    assert out.reason.endswith("; ask someone for whom it holds to take it"), out.reason


RULE = DOMAIN[DOMAIN.index("rules:"):DOMAIN.index("transitions:")]
