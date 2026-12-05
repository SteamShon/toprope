"""A move the preconditions allow and an invariant refuses (the PoC rerun's G1 and G5).

The gate refuses such a move (`invariant-guard`), so no state breaks and, before, the harness passed:
the exploration looks for broken states, and a generated case expects the same refusal from the
reference model. But the declaration says yes and no to the same step: the caller reads the
invariant's sentence instead of the rule, and a change a rule should allow goes to a person.
It hides at a limit: a proposal just past a cap (G1), a raise just past the automatic step (G5).
"""
import copy

import yaml

from toprope.decl import Domain
from toprope.harness import run_harness

BUDGETS = yaml.safe_load("""
domain: budgets
version: 1
roles: [analyst, lead]
objects:
  Campaign:
    description: A campaign with a daily budget under the client's cap.
    properties:
      change: {enum: [none, proposed]}
      daily_budget: {type: integer}
      cap: {type: integer}
      proposed_budget: {type: integer}
actions:
  propose:
    description: Propose a new daily budget.
    actor: [analyst]
    target: Campaign
    params: {daily_budget: {type: integer}}
    preconditions:
      - {id: under-the-cap, check: params.daily_budget <= target.cap, reason: Not above the client's cap.}
    effects:
      - set: {target.proposed_budget: params.daily_budget}
  approve:
    description: Approve the proposed budget.
    actor: [lead]
    target: Campaign
    effects:
      - set: {target.daily_budget: target.proposed_budget}
  auto_approve:
    description: Approve a small raise without a person.
    actor: [system]
    target: Campaign
    preconditions:
      - {id: small-step, check: target.proposed_budget <= target.daily_budget + 100, reason: Only a small raise.}
    effects:
      - set: {target.daily_budget: target.proposed_budget}
transitions:
  Campaign:
    field: change
    matrix:
      none:     {propose: proposed, approve: {deny: "Nothing proposed."}, auto_approve: {deny: "Nothing proposed."}}
      proposed: {propose: {deny: "Already proposed."}, approve: none, auto_approve: none}
invariants:
  - {id: never-above-the-cap, "on": Campaign, check: target.daily_budget <= target.cap,
     reason: A campaign's daily budget never exceeds the client's cap.}
world:
  fixtures:
    - Campaign: {id: C-1, change: none, daily_budget: 1000, cap: 5000, proposed_budget: 1000}
""")


def _run(spec):
    return run_harness(Domain.model_validate(spec), levels=("model",), explore_examples=0, mechanical=0,
                       races=False)


def _contradictions(r):
    return [f for f in r.findings if f.kind == "contradiction"]


def test_a_consistent_declaration_reports_no_contradiction():
    r = _run(BUDGETS)
    assert _contradictions(r) == [], r.summary()


def test_a_cap_precondition_wider_than_its_invariant_is_reported_with_the_path_to_it():
    g1 = copy.deepcopy(BUDGETS)   # the cap check doubled: the precondition lets 5001..10000 through
    g1["actions"]["propose"]["preconditions"][0]["check"] = "params.daily_budget <= target.cap * 2"
    r = _run(g1)
    found = _contradictions(r)
    assert [f.detail["action"] for f in found] == ["approve"], r.summary()
    first = found[0].detail["path"][0]
    assert first.startswith("analyst propose") and found[0].detail["path"][-1].startswith("lead approve")
    assert 5000 < int(first.split("'daily_budget': ")[1].rstrip("}")) <= 10000   # past the cap, within the check
    assert "never exceeds the client's cap" in found[0].detail["reason"]
    assert not r.ok
    assert any("says yes and no to the same step" in s for s in r.stories)


def test_an_automatic_step_wider_than_the_invariant_is_reported():
    g5 = copy.deepcopy(BUDGETS)   # the automatic step reaches past the cap the invariant keeps
    g5["world"]["fixtures"][0]["Campaign"].update(daily_budget=4950)
    g5["invariants"].append({"id": "small-raises-only-by-rule", "on": "Campaign",
                             "check": "target.daily_budget <= 5000 or target.change == 'proposed'",
                             "reason": "An automatic raise stays small."})
    g5["actions"]["auto_approve"]["preconditions"][0]["check"] = \
        "target.proposed_budget <= target.daily_budget + 200"
    g5["actions"]["propose"]["preconditions"][0]["check"] = "params.daily_budget <= target.cap * 2"
    r = _run(g5)
    assert "auto_approve" in {f.detail["action"] for f in _contradictions(r)}, r.summary()
