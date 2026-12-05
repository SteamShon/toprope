"""Params read off the target (gaps 4 and 8, umbrella #335).

A precondition that compares a param with what the target holds (`params.v == target.v`,
`params.amount <= target.limit`) is met by no default param (`1`). Before:
- the small world grew only with default params, so a stage behind such a value was never reached;
- the cell behind an equality was always refused, so a break that sends it elsewhere survived
  (three such mutants survived in a PoC, where two values had to match at once).
"""
import yaml

from toprope.decl import Domain
from toprope.harness import run_harness
from toprope.harness.mutants import run_mutants

LEVELS = yaml.safe_load("""
domain: levels
version: 1
roles: [owner]
objects:
  Item:
    description: An item with a level and a limit.
    properties:
      status: {enum: [open, escalated]}
      level: {type: integer}
      limit: {type: integer}
actions:
  raise_level:
    description: Raise the level, up to the limit.
    actor: [owner]
    target: Item
    params: {amount: {type: integer}}
    preconditions:
      - {id: under-limit, check: params.amount <= target.limit, reason: Not above the limit.}
    effects:
      - set: {target.level: params.amount}
    event: LevelRaised
  escalate:
    description: Escalate an item at its limit.
    actor: [owner]
    target: Item
    preconditions:
      - {id: at-limit, check: target.level >= target.limit, reason: Only an item at its limit.}
    event: Escalated
transitions:
  Item:
    field: status
    matrix:
      open:      {raise_level: open, escalate: escalated}
      escalated: {raise_level: {deny: "Escalated."}, escalate: {deny: "Already escalated."}}
world:
  fixtures:
    - Item: {id: I-1, status: open, level: 0, limit: 100}
""")

SEEN = yaml.safe_load("""
domain: seen
version: 1
roles: [owner]
objects:
  Item:
    description: An item whose value the host reads.
    properties:
      status: {enum: [open, waiting]}
      v: {type: integer}
      w: {type: integer}
actions:
  wait:
    description: Wait for a change.
    actor: [owner]
    target: Item
    event: Waiting
  observe:
    description: Record the value the host read.
    actor: [system]
    target: Item
    params: {v: {type: integer}, w: {type: integer}}
    preconditions:
      - {id: no-drift, check: "target.status == 'open' or (params.v == target.v and params.w == target.w)",
         reason: The values moved while it waited.}
    effects:
      - set: {target.v: params.v, target.w: params.w}
    event: Observed
transitions:
  Item:
    field: status
    matrix:
      open:    {wait: waiting, observe: open}
      waiting: {wait: {deny: "Already waiting."}, observe: waiting}
world:
  fixtures:
    - Item: {id: I-1, status: open, v: 7, w: 9}
""")


def test_the_world_grows_with_a_param_at_the_target_s_limit():
    r = run_harness(Domain.model_validate(LEVELS), levels=("model",), races=False)
    assert r.coverage["unreachable"] == {}
    c = r.coverage["cells"]
    assert c["covered"]["model"] == c["decided"]


def test_a_cell_behind_an_equality_with_the_target_is_taken_so_its_break_is_caught():
    out = run_mutants(Domain.model_validate(SEEN))
    assert out["total"] > 0
    assert out["survived"] == []


def test_each_state_s_cell_behind_an_equality_is_taken():
    # Two waiting states: the matched read is tried in each, not only in the first.
    raw = yaml.safe_load(yaml.safe_dump(SEEN))
    raw["objects"]["Item"]["properties"]["status"]["enum"] = ["open", "waiting", "held"]
    raw["actions"]["hold"] = {"description": "Hold it.", "actor": ["owner"], "target": "Item", "event": "Held"}
    # Only a value the default params do not give (1) can wait, so no default read matches.
    raw["actions"]["wait"]["preconditions"] = [{"id": "big", "check": "target.v > 5", "reason": "Too small."}]
    m = raw["transitions"]["Item"]["matrix"]
    m["open"]["hold"] = {"deny": "Not waiting."}
    m["waiting"]["hold"] = "held"
    m["held"] = {"wait": {"deny": "Held."}, "observe": "held", "hold": {"deny": "Already held."}}
    out = run_mutants(Domain.model_validate(raw))
    assert out["total"] > 0
    assert out["survived"] == []
