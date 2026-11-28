"""ADR-0059: timers and reactions, the actions the `system` actor takes. Timers fire when the
execution ticks, once per entry into a state; reactions follow a change to related objects."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from toprope.decl import Domain, validate_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.store import open_store

T0 = datetime(2026, 11, 28, 9, tzinfo=timezone.utc)

DOMAIN = {
    "domain": "data", "version": 1, "roles": ["engineer"],
    "objects": {
        "Table": {"description": "t", "properties": {"state": {"enum": ["healthy", "stale", "broken"]},
                                                      "rows": {"type": "integer", "optional": True}}},
        "Segment": {"description": "s", "properties": {"stage": {"enum": ["draft", "published", "held"]}}}},
    "links": {"reads": {"from": "Segment", "to": "Table", "cardinality": "many-to-many"}},
    "transitions": {
        "Table": {"field": "state", "initial": "healthy", "matrix": {
            "healthy": {"mark_stale": "stale", "break_table": "broken", "count_rows": "healthy"},
            "stale": {"mark_stale": "n/a", "break_table": "broken", "count_rows": "healthy"},
            "broken": {"mark_stale": "n/a", "break_table": "n/a", "count_rows": "broken"}}},
        "Segment": {"field": "stage", "initial": "draft", "matrix": {
            "draft": {"hold_segment": "held"}, "published": {"hold_segment": "held"},
            "held": {"hold_segment": "n/a"}}}},
    "actions": {
        "mark_stale": {"description": "m", "actor": ["system"], "target": "Table",
                       "preconditions": [{"id": "has-rows", "reason": "No rows were ever counted.",
                                          "check": "exists(target.rows)"}]},
        "break_table": {"description": "b", "actor": ["engineer"], "target": "Table"},
        "count_rows": {"description": "c", "actor": ["engineer"], "target": "Table",
                       "params": {"rows": {"type": "integer"}}, "effects": [{"set": {"target.rows": "params.rows"}}]},
        "hold_segment": {"description": "h", "actor": ["system", "engineer"], "target": "Segment"}},
    "timers": {"stale-after-an-hour": {"on": "Table", "in_state": "healthy", "after": {"hours": 1},
                                       "do": "mark_stale"}},
    "reactions": {"hold-readers": {"on": "Table", "when": "new.state == 'broken'", "to": "referrers('reads')",
                                   "do": "hold_segment"}},
}


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def run(raw=DOMAIN):
    clock = Clock()
    ex = Execution(Domain.model_validate(raw), open_store("memory"),
                   StaticIdentity({"e": Caller(Actor("e", "person", ("engineer",)))}), clock=clock)
    return ex, clock


def test_a_timer_fires_once_its_delay_has_passed_and_only_once_per_entry():
    ex, clock = run()
    ex.seed("Table", {"id": "T1", "state": "healthy", "rows": 10})
    clock.now = T0 + timedelta(minutes=59)
    assert ex.tick() == []
    clock.now = T0 + timedelta(minutes=61)
    [fired] = ex.tick()
    assert (fired["timer"], fired["object"], fired["status"]) == ("stale-after-an-hour", "T1", "ok")
    assert ex.state("T1")["state"] == "stale"
    assert ex.tick() == []                                            # not healthy any more
    assert ex.submit("e", "count_rows", "T1", {"rows": 12}, "k1").ok  # back to healthy: a new entry
    clock.now += timedelta(minutes=30)
    assert ex.tick() == []
    clock.now += timedelta(minutes=31)
    assert [f["status"] for f in ex.tick()] == ["ok"] and ex.state("T1")["state"] == "stale"


def test_a_timer_goes_through_the_gate_and_its_refusal_is_recorded():
    ex, clock = run()
    ex.seed("Table", {"id": "T2", "state": "healthy"})               # no rows: the precondition refuses
    clock.now = T0 + timedelta(hours=2)
    [fired] = ex.tick()
    assert (fired["status"], fired["code"]) == ("denied", "has-rows")
    assert ex.state("T2")["state"] == "healthy"
    assert [f["code"] for f in ex.tick()] == ["has-rows"]             # the same entry: the same answer


def test_a_reaction_holds_every_segment_that_reads_a_broken_table():
    ex, _ = run()
    ex.seed("Table", {"id": "T1", "state": "healthy"})
    ex.seed("Table", {"id": "T9", "state": "healthy"})
    ex.seed("Segment", {"id": "S1", "stage": "published", "reads": ["T1"]})
    ex.seed("Segment", {"id": "S2", "stage": "draft", "reads": ["T1", "T9"]})
    ex.seed("Segment", {"id": "S3", "stage": "published", "reads": ["T9"]})
    assert ex.submit("e", "break_table", "T1", {}, "k1").ok
    assert [ex.state(s)["stage"] for s in ("S1", "S2", "S3")] == ["held", "held", "published"]
    held = ex.history("S1")[-1]
    assert held.actor["id"] == "system" and held.causation == "reaction:hold-readers"


def test_a_reaction_fires_when_its_condition_becomes_true_not_while_it_stays_true():
    ex, _ = run()
    ex.seed("Table", {"id": "T1", "state": "broken"})
    ex.seed("Segment", {"id": "S1", "stage": "draft", "reads": ["T1"]})
    assert ex.submit("e", "count_rows", "T1", {"rows": 3}, "k1").ok     # still broken: no reaction
    assert ex.state("S1")["stage"] == "draft"


CHAIN = {
    "domain": "chain", "version": 1, "roles": ["p"],
    "objects": {"Node": {"description": "n", "properties": {"lit": {"type": "boolean", "optional": True}}}},
    "links": {"next": {"from": "Node", "to": "Node", "cardinality": "many-to-one"}},
    "actions": {"light": {"description": "l", "actor": ["p", "system"], "target": "Node",
                          "effects": [{"set": {"target.lit": "true"}}]}},
    "reactions": {"pass-it-on": {"on": "Node", "when": "new.lit == true", "to": "next", "do": "light"}},
}


def test_reactions_chain_to_a_depth_of_three_and_record_where_they_stop():
    ex = Execution(Domain.model_validate(CHAIN), open_store("memory"),
                   StaticIdentity({"p": Caller(Actor("p", "person", ("p",)))}))
    for i in range(1, 6):
        ex.seed("Node", {"id": f"N{i}", **({"next": f"N{i + 1}"} if i < 5 else {})})
    assert ex.submit("p", "light", "N1", {}, "k1").ok
    assert [bool(ex.state(f"N{i}").get("lit")) for i in range(1, 6)] == [True, True, True, True, False]
    assert [e.payload["code"] for e in ex.store.read_attempts("N4")] == ["reaction-depth"]


def issues(raw):
    return {(i.code, i.where) for i in validate_domain(Domain.model_validate(raw)) if i.severity == "error"}


def changed(path, value):
    raw = copy.deepcopy(DOMAIN)
    cur = raw
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value
    return raw


def test_timers_and_reactions_are_validated():
    assert issues(DOMAIN) == set()
    assert ("not-system", "timers.stale-after-an-hour.do") in issues(
        changed(["actions", "mark_stale", "actor"], ["engineer"]))
    assert ("timer-never-fires", "timers.stale-after-an-hour.do") in issues(
        changed(["timers", "stale-after-an-hour", "in_state"], "broken"))
    assert ("wrong-object", "reactions.hold-readers.do") in issues(
        changed(["reactions", "hold-readers", "do"], "break_table"))
    assert ("unknown-link", "reactions.hold-readers.to") in issues(
        changed(["reactions", "hold-readers", "to"], "referrers('nope')"))
    assert ("needs-params", "timers.stale-after-an-hour.do") in issues(
        changed(["timers", "stale-after-an-hour", "do"], "count_rows"))
    raw = changed(["timers", "stale-after-an-hour", "after"], {"hours": 1, "days": 1})
    with pytest.raises(Exception, match="exactly one"):
        Domain.model_validate(raw)


def test_toprope_run_ticks_once(tmp_path, capsys):
    import yaml
    from toprope.adapters.cli import main
    raw = copy.deepcopy(DOMAIN)
    raw["world"] = {"fixtures": [{"Table": {"id": "T1", "state": "healthy", "rows": 1}}]}
    f = tmp_path / "d.domain.yaml"
    f.write_text(yaml.safe_dump(raw))
    store = f"sqlite:{tmp_path / 'e.db'}"
    main(["--domain", str(f), "--store", store, "--seed", "tick"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["fired"] == []                                          # seeded now: not due yet
