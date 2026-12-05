"""Facts a rule may trust (ADR-0069 §3, gap 1 of umbrella #335).

Before, a rule such as "raise only when pacing is above 90%" read a value the host had written at
some point; nothing said which action records it or how old it may be. Now a property says which
action records it and how long it holds, and a rule that reads it when it is older, or never
recorded, refuses (`stale`) with the action to run.
"""
from datetime import datetime, timedelta, timezone

from toprope.decl import Domain, validate_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

import yaml

RAW = yaml.safe_load("""
domain: pacing
version: 1
roles: [media_lead]
objects:
  Campaign:
    description: A campaign whose pacing the host reads from the platform.
    properties:
      status: {enum: [live]}
      daily_budget: {type: integer}
      pacing_pct: {type: integer, observed: {by: read_pacing, fresh_for: {hours: 1}}}
actions:
  read_pacing:
    description: Record the pacing the host read.
    actor: [system]
    target: Campaign
    params: {pct: {type: integer}}
    effects:
      - set: {target.pacing_pct: params.pct}
    event: PacingRead
  raise_budget:
    description: Raise the budget of a campaign that is spending.
    actor: [media_lead]
    target: Campaign
    params: {to: {type: integer}}
    preconditions:
      - {id: spending, check: target.pacing_pct > 90, reason: Raise only a campaign that spends its budget.}
    effects:
      - set: {target.daily_budget: params.to}
    event: BudgetRaised
transitions:
  Campaign:
    field: status
    matrix:
      live: {read_pacing: live, raise_budget: live}
world:
  fixtures:
    - Campaign: {id: C-1, status: live, daily_budget: 100, pacing_pct: 95}
""")

T0 = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def _execution(clock):
    ex = Execution(Domain.model_validate(RAW), MemoryEventStore(),
                   StaticIdentity({"m": Caller(Actor("mia", "person", ("media_lead",)))}), clock=clock)
    ex.seed_world()
    return ex


def test_a_rule_does_not_trust_a_value_never_recorded_or_too_old():
    clock = Clock()
    ex = _execution(clock)
    out = ex.submit("m", "raise_budget", "C-1", {"to": 120}, idempotency_key="r1")
    assert (out.status, out.code) == ("denied", "stale")
    assert "Campaign.pacing_pct has never been recorded" in out.reason
    assert "record it again with `read_pacing`" in out.reason
    assert ex.record("read_pacing", "C-1", {"pct": 96}, idempotency_key="p1").ok
    assert ex.submit("m", "raise_budget", "C-1", {"to": 120}, idempotency_key="r2").ok
    clock.now = T0 + timedelta(hours=2)
    out = ex.submit("m", "raise_budget", "C-1", {"to": 140}, idempotency_key="r3")
    assert out.code == "stale" and "recorded 2.0 hours ago, longer than it holds" in out.reason


def test_the_recording_action_must_set_the_value():
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    raw["objects"]["Campaign"]["properties"]["pacing_pct"]["observed"]["by"] = "raise_budget"
    issues = [i for i in validate_domain(Domain.model_validate(raw)) if i.code == "observed-by"]
    assert issues and "`raise_budget` is not an action on Campaign that sets `target.pacing_pct`" in issues[0].message


def test_the_harness_starts_from_fresh_reads_and_tries_a_stale_one():
    from toprope.harness import run_harness
    from toprope.harness.run import Harness
    d = Domain.model_validate(RAW)
    cases = {c.id: c for c in Harness(d).planner.cases()}
    stale = cases["stale:raise_budget.pacing_pct"]
    assert stale.expect == {"status": "denied", "code": "stale"}
    r = run_harness(d, levels=("model", "execution"), races=False)
    assert r.ok, r.summary()


def _harness(raw=RAW):
    from toprope.harness import run_harness
    return run_harness(Domain.model_validate(raw), levels=("model",), explore_examples=0, mechanical=0, races=False)


def test_the_harness_reads_a_fact_a_minute_either_side_of_how_long_it_holds():
    r = _harness()
    assert r.ok, r.summary()
    from toprope.harness.cases import Planner
    from toprope.harness.world import grow_world
    from datetime import datetime as dt
    w = grow_world(Domain.model_validate(RAW))
    ids = {c.id: c for c in Planner(w, lambda: dt(2026, 1, 1, tzinfo=timezone.utc)).cases()}
    assert ids["stale:raise_budget.pacing_pct:just-after"].expect == {"status": "denied", "code": "stale"}
    assert ids["stale:raise_budget.pacing_pct:just-before"].expect["status"] == "ok"


def test_a_level_that_counts_a_facts_age_on_another_clock_is_caught_at_the_bound(monkeypatch):
    # Before, only a never-recorded fact was tried: a level whose clock ran behind, or that counted
    # whole hours, trusted a read past `fresh_for` and the harness passed.
    from toprope.semantics.interpreter import Interpreter
    stale = Interpreter._stale
    monkeypatch.setattr(Interpreter, "_stale",
                        lambda self, obj, cur, checks, at: stale(self, obj, cur, checks, at - timedelta(minutes=2)))
    r = _harness()
    assert "stale:raise_budget.pacing_pct:just-after" in {f.case for f in r.findings}, r.summary()


def test_the_capability_diff_warns_when_a_fact_is_trusted_longer_or_no_longer_observed():
    # The rerun's seeded flaw G3 (24 hours become 48) changed no check's result.
    import copy

    from toprope.check.capability import capability_diff
    old = Domain.model_validate(RAW)
    longer = copy.deepcopy(RAW)
    longer["objects"]["Campaign"]["properties"]["pacing_pct"]["observed"]["fresh_for"] = {"hours": 2}
    found = capability_diff(Domain.model_validate(longer), old)
    assert ("warning", "objects.Campaign.properties.pacing_pct",
            "Campaign.pacing_pct is now trusted for 2 hours after it is read, was 1 hours") in found
    gone = copy.deepcopy(RAW)
    del gone["objects"]["Campaign"]["properties"]["pacing_pct"]["observed"]
    assert any(s == "warning" and "no longer observed" in m for s, _, m in capability_diff(Domain.model_validate(gone), old))
    assert [x for x in capability_diff(old, Domain.model_validate(longer)) if x[0] == "warning"] == []
