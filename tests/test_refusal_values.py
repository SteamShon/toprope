"""A refusal says the values the failed check read from the target (item 3 round 2, PoC).

Before, a precondition's refusal quoted the check and the values of the settings it read, but not
the target's own values: `params.daily_budget <= target.account.max_daily_budget` without the cap.
An agent that wanted to fix its proposal had to guess the cap by trying lower values, and one
stopped instead. Now the refusal also says what the target holds now.
"""
from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

DOMAIN = """
domain: budgets
version: 1
roles: [analyst]
objects:
  Account:
    description: A client's account.
    properties:
      max_daily_budget: {type: integer}
  Campaign:
    description: A campaign.
    properties:
      status: {enum: [live]}
      daily_budget: {type: integer}
links:
  account: {from: Campaign, to: Account, cardinality: many-to-one, required: true}
actions:
  set_budget:
    description: Set a campaign's daily budget.
    actor: [analyst]
    target: Campaign
    params:
      daily_budget: {type: integer}
    preconditions:
      - id: under-cap
        check: params.daily_budget <= target.account.max_daily_budget
        reason: The client's contract caps the daily budget.
    event: BudgetSet
  top_up:
    description: Raise a campaign to its account's cap.
    actor: [analyst]
    target: Campaign
    preconditions:
      - id: below-cap
        check: target.daily_budget < target.account.max_daily_budget
        reason: The campaign is already at the cap.
    event: ToppedUp
transitions:
  Campaign:
    field: status
    matrix:
      live: {set_budget: live, top_up: live}
"""


def _ex(tmp_path):
    (tmp_path / "budgets.domain.yaml").write_text(DOMAIN)
    d = load_domain(tmp_path / "budgets.domain.yaml")
    ex = Execution(d, MemoryEventStore(), StaticIdentity({"eli": Caller(Actor("eli", "person", ("analyst",)))}))
    ex.seed("Account", {"id": "A-1", "max_daily_budget": 500})
    ex.seed("Campaign", {"id": "C-1", "status": "live", "daily_budget": 350, "account": "A-1"})
    return ex


def test_a_refusal_says_the_target_values_its_check_read(tmp_path):
    ex = _ex(tmp_path)
    out = ex.submit("eli", "set_budget", "C-1", {"daily_budget": 700}, idempotency_key="k1")
    assert out.code == "under-cap", out
    assert "now target.account.max_daily_budget is 500" in out.reason, out.reason


def test_what_an_actor_can_do_says_the_target_values_too(tmp_path):
    # The list of what a caller can do now gives the same refusal, without params.
    ex = _ex(tmp_path)
    ex.seed("Campaign", {"id": "C-2", "status": "live", "daily_budget": 500, "account": "A-1"})
    why = ex.action_options("C-2", Caller(Actor("eli", "person", ("analyst",))))["top_up"]
    assert why is not None and why[0] == "below-cap", why
    assert "now target.daily_budget is 500, target.account.max_daily_budget is 500" in why[1], why

