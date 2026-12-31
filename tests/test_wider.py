"""The harness's second search (`harness/wider.py`): a break TLC finds is one the harness finds too, and a
trace of TLC's that ends at the gate's own guard is replayed, whatever takes the last move."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain
from toprope.harness import Harness
from toprope.harness.wider import explore_wider

HERE = Path(__file__).parent
FOUND = {"joint/budget-account.kept-list": "total", "joint/budget-account.made": "total", "tla/review/aggjoint": "small",
         "tla/review/create-stage": "one", "tla/review/dupsum": "tot", "tla/review/foreach": "vip-live", "tla/review/fresh": "cap",
         "tla/review/keyset-unsound": "one", "tla/review/manylist": "one", "tla/review/njrule": "ok-live",
         "tla/review/optional-in-a-step": "small-budget", "tla/review/optional": "small-budget", "tla/review/statefield2": "ok"}
tlc = pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")


def broken(d: Domain) -> list[dict]:
    r = Harness(d, levels=("model",)).run(races=False)
    return [f.detail for f in r.findings if f.kind == "exploration"]


@pytest.mark.parametrize("name", FOUND)
def test_a_break_only_tlc_found_is_found_and_told(name):
    d = load_domain(HERE / f"{name}.domain.yaml")
    r = Harness(d, levels=("model",)).run(races=False)
    assert [f.detail["invariant"] for f in r.findings if f.kind == "exploration"] == [FOUND[name]]
    assert "would no longer hold" in r.stories[0]


def test_the_story_says_what_each_step_was_given():
    r = Harness(load_domain(HERE / "tla/review/statefield2.domain.yaml"), levels=("model",)).run(races=False)
    assert "(to held)" in r.stories[0]


@pytest.mark.parametrize("name", ["joint/budget-account", "tla/review/keyset-false", "tla/review/optenum",
                                  "tla/review/optional-left-out", "tla/review/rescreate"])
def test_what_tlc_finds_no_break_in_has_none_here(name):
    assert not broken(load_domain(HERE / f"{name}.domain.yaml"))


def test_the_search_stops_after_its_number_of_commands_and_says_so():
    d = load_domain(HERE / "joint/budget-account.domain.yaml")
    got = explore_wider(Harness(d, levels=("model",)), depth=5, known=set(), max_commands=50)
    assert (got["commands"], got["complete"], got["counterexample"]) == (50, False, None)
    assert Harness(d, levels=("model",)).run(races=False).exploration["wider"]["commands"] > 50


def test_a_break_reported_already_does_not_hide_another():
    """Without `known`, the search would stop at the first each time."""
    d = load_domain(HERE / "tla/review/statefield2.domain.yaml")
    h = Harness(d, levels=("model",))
    assert explore_wider(h, depth=5, known=set())["counterexample"]["invariant"] == "ok"
    assert explore_wider(h, depth=5, known={"ok"})["counterexample"] is None


def light(how: str) -> Domain:
    """A lamp must not be hot while it is on. It is made hot with no check: by an operation's step, a reaction or a timer."""
    raw = {
        "domain": "lamps", "version": 1, "purpose": {"problem": "x"}, "roles": ["keeper"],
        "objects": {"Lamp": {"description": "l", "properties": {"state": {"enum": ["on", "off"]}, "hot": {"type": "boolean"}}},
                    "Switch": {"description": "s", "properties": {"used": {"type": "boolean"}}}},
        "links": {"lamp": {"from": "Switch", "to": "Lamp", "cardinality": "many-to-one"}},
        "actions": {"heat": {"description": "h", "actor": ["system"], "target": "Lamp", "effects": [{"set": {"target.hot": True}}]},
                    "use": {"description": "u", "actor": ["keeper"], "target": "Switch", "effects": [{"set": {"target.used": True}}]}},
        "transitions": {"Lamp": {"field": "state", "matrix": {"on": {"heat": "on"}, "off": {"heat": "off"}}}},
        "invariants": [{"id": "cool", "on": "Lamp", "check": "target.state != 'on' or target.hot != true", "reason": "Not hot while on."},
                       {"id": "any", "on": "Switch", "scope": "cross", "check": "target.used != true or target.used == true", "reason": "x"}],
        "world": {"fixtures": [{"Lamp": {"id": "L-1", "state": "on", "hot": False}}, {"Switch": {"id": "S-1", "lamp": "L-1", "used": False}}]}}
    if how == "operation":
        raw["operations"] = {"warm": {"description": "w", "actor": ["keeper"], "params": {"lamp": {"ref": "Lamp"}},
                                      "steps": [{"do": "heat", "target": "params.lamp"}]}}
    elif how == "reaction":
        raw["reactions"] = {"warm": {"on": "Switch", "when": "new.used == true", "to": "lamp", "do": "heat"}}
    else:
        raw["timers"] = {"warm": {"on": "Lamp", "in_state": "on", "after": {"days": 1}, "do": "heat"}}
    return Domain.model_validate(raw)


@pytest.mark.parametrize("how", ["operation", "reaction", "timer"])
def test_a_step_the_guard_stops_is_a_break_whoever_takes_it(how):
    found = broken(light(how)) or [
        f.detail for f in Harness(light(how), levels=("model",)).run(races=False).findings if f.kind == "invariant"]
    assert found and "Not hot while on." in str(found) or found[0].get("invariant") == "cool"


@tlc
@pytest.mark.parametrize("how", ["operation", "reaction", "timer"])
def test_a_trace_that_ends_at_the_guard_is_replayed_whoever_takes_it(tmp_path, how):
    from toprope.tla.tlc import model_check
    r = model_check(light(how), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["judged"] == "violation: known" and r["replay"]["reproduced"]


@pytest.mark.parametrize("order, holds", [(["S-2", "S-1"], True), (["S-1", "S-2"], False)])
def test_the_explorer_takes_a_kept_list_in_its_own_order(order, holds):
    from test_fan_out import missing
    raw, _ = missing(order)
    raw["links"]["after"] = {"from": "Store", "to": "Store", "cardinality": "many-to-one"}
    raw["world"]["fixtures"][2]["Store"]["after"] = "S-2"
    raw["invariants"] = [{"id": "in-order", "on": "Store", "scope": "cross", "reason": "S-2 comes off first.",
                          "check": "target.state != 'pulled' or target.after == null or target.after.state == 'pulled'"}]
    assert bool(broken(Domain.model_validate(raw))) is not holds
