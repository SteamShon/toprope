"""The harness reports an object nobody can move: a state that is not final, reached from the
examples, where every person's every action is refused. Found on a declaration where a step was
taken only "under the thresholds" and another only "over them", and a package that failed review
under the thresholds could take neither; no check said so."""
from pathlib import Path

import yaml

from toprope.decl import Domain, load_domain
from toprope.harness.run import run_harness

ROOT = Path(__file__).resolve().parents[1]

GATE = yaml.safe_load("""
domain: gate
version: 1
roles: [planner, reviewer]
objects:
  Package:
    description: A package to approve.
    properties:
      state: {enum: [reviewed, escalated, approved]}
      passed: {type: boolean}
      under: {type: boolean}
actions:
  auto_approve:
    description: Approve it under the thresholds, once the review passed.
    actor: [planner]
    target: Package
    preconditions:
      - {id: under, check: "target.under == true", reason: Only under the thresholds.}
      - {id: passed, check: "target.passed == true", reason: Only when the review passed.}
  escalate:
    description: Send it to a person, over the thresholds.
    actor: [planner]
    target: Package
    preconditions:
      - {id: over, check: "target.under == false", reason: Only over the thresholds.}
  approve:
    description: A person approves an escalated package.
    actor: [reviewer]
    target: Package
transitions:
  Package:
    field: state
    matrix:
      reviewed: {auto_approve: approved, escalate: escalated, approve: {deny: Not escalated.}}
      escalated: {auto_approve: {deny: Waiting for a person.}, escalate: {deny: Already escalated.}, approve: approved}
      approved: {auto_approve: {deny: Done.}, escalate: {deny: Done.}, approve: {deny: Done.}}
world:
  fixtures:
    - Package: {id: P-1, state: reviewed, passed: true, under: true}
    - Package: {id: P-2, state: reviewed, passed: true, under: false}
    - Package: {id: P-3, state: reviewed, passed: false, under: true}
""")


def report(d: Domain):
    return run_harness(d, levels=("model",), explore_examples=0, races=False, mechanical=0)


def test_a_package_neither_step_allows_is_reported_stuck():
    r = report(Domain.model_validate(GATE))
    assert r.coverage["stuck"] == ["Package.reviewed"]
    w = next(w for w in r.warnings if w.kind == "stuck")
    assert w.detail["example"] == "P-3"
    assert "auto_approve is refused (passed)" in w.detail["reason"] and "escalate is refused (over)" in w.detail["reason"]
    assert "stuck states (from the examples): Package.reviewed" in r.summary()
    assert r.ok                                         # a warning: it may be meant


def test_a_state_where_every_action_is_refused_is_final_not_stuck():
    r = report(Domain.model_validate(GATE))
    assert "Package.approved" not in r.coverage["stuck"]


def test_an_undecided_way_out_is_named():
    raw = yaml.safe_load(yaml.safe_dump(GATE))
    raw["transitions"]["Package"]["matrix"]["approved"]["escalate"] = "undecided"
    w = next(w for w in report(Domain.model_validate(raw)).warnings if w.case == "stuck:Package.approved")
    assert w.detail["undecided"] == ["escalate"] and "decide escalate in this stage" in w.detail["reason"]


def test_what_the_worker_may_still_move_is_not_judged():
    raw = yaml.safe_load(yaml.safe_dump(GATE))
    raw["actions"]["escalate"]["actor"] = ["system"]
    assert report(Domain.model_validate(raw)).coverage["stuck"] == []


def test_a_check_that_reads_other_objects_may_lift_and_is_not_stuck():
    # A started recall closes once every store has pulled the lot: the stores move, not the recall.
    assert report(load_domain(ROOT / "examples" / "recall" / "recall.domain.yaml")).coverage["stuck"] == []
