"""A stage reached only through an example the next step refuses is still left (gap 3, umbrella #335),
and cells the declared moves reach but the small world never does are named, not passed over.

Before: the growth explored one instance per stage. With an example in `proposed` that cannot be
approved, every `proposed` the growth made later was dropped, so `approved` and `shipped` were never
reached; 12 of 24 cells went untested and the harness said PASS, as a PoC found (88 of 176).
"""
from pathlib import Path

import yaml

from toprope.decl import Domain, load_domain
from toprope.harness import run_harness

ROOT = Path(__file__).resolve().parent.parent
ITEMS = yaml.safe_load("""
domain: items
version: 1
roles: [maker, checker]
objects:
  Item:
    description: An item.
    properties:
      status: {enum: [draft, proposed, approved, shipped]}
      big: {type: boolean}
actions:
  propose: {description: Propose it., actor: [maker], target: Item, event: ItemProposed}
  approve:
    description: Approve it.
    actor: [checker]
    target: Item
    preconditions:
      - {id: not-big, check: target.big == false, reason: A big item is not approved here.}
    event: ItemApproved
  ship: {description: Ship it., actor: [maker], target: Item, event: ItemShipped}
transitions:
  Item:
    field: status
    matrix:
      draft:    {propose: proposed, approve: {deny: "Propose it first."}, ship: {deny: "Not approved."}}
      proposed: {propose: {deny: "Already proposed."}, approve: approved, ship: {deny: "Not approved."}}
      approved: {propose: {deny: "Already approved."}, approve: {deny: "Already approved."}, ship: shipped}
      shipped:  {propose: {deny: "Shipped."}, approve: {deny: "Shipped."}, ship: {deny: "Shipped."}}
world:
  fixtures:
    - Item: {id: I-big, status: proposed, big: true}
    - Item: {id: I-1, status: draft, big: false}
""")


def test_a_stage_reached_through_a_refused_example_is_still_left():
    r = run_harness(Domain.model_validate(ITEMS), levels=("model",), races=False)
    c = r.coverage["cells"]
    assert (c["covered"]["model"], c["decided"], c["gaps"]) == (24, 24, [])
    assert r.coverage["unreachable"] == {}


def test_a_reachable_stage_the_small_world_never_reaches_is_named_in_the_headline():
    # The recall's `closed` needs two approvals; the small world has one person per role.
    r = run_harness(load_domain(ROOT / "examples/recall/recall.domain.yaml"), levels=("model",), races=False)
    assert r.ok
    untested = [w for w in r.warnings if w.kind == "untested"]
    assert [(w.case, w.detail["cells"]) for w in untested] == [("untested:Recall.closed", 6)]
    assert "Fix: add an example in closed" in untested[0].detail["reason"]
    assert r.summary().splitlines()[0].endswith(
        ", but 6 of 24 decided cells untested: Recall.closed reachable, never reached")
