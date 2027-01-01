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


# -- what the review of 2026-12-31 found -------------------------------------------------------------
NO = {"deny": "No."}


def act(target: str, **more) -> dict:
    return {"description": "d", "actor": ["clerk"], "target": target, **more}


def world(objects: dict, actions: dict, stages: dict, invariants: list, fixtures: list, **more) -> Domain:
    """Each object goes through its stages in order: `stages` has, per type, the action that leaves each stage."""
    transitions = {}
    for o, path in stages.items():
        names = [*path, "end"]
        objects[o]["state"] = {"enum": names}
        transitions[o] = {"field": "state", "initial": names[0], "matrix": {
            s: {a: (names[k + 1] if a == path[s] else NO) for a in path.values()} if s in path else {a: NO for a in path.values()}
            for k, s in enumerate(names)}}
    return Domain.model_validate({
        "domain": "w", "version": 1, "purpose": {"problem": "x"}, "roles": ["clerk", "boss"],
        "objects": {o: {"description": "d", "properties": p} for o, p in objects.items()}, "actions": actions,
        "transitions": transitions, "invariants": [{"reason": f"{i['id']}.", **i} for i in invariants],
        "world": {"fixtures": fixtures}, **more})


def sized(invariants: tuple = (), extra: tuple = (), **end) -> Domain:
    """An item is given its size, then ends. Ending a large one breaks `small`, two moves from the start."""
    return world({"P": {"n": {"type": "integer"}, "note": {"type": "string"}}, "Q": {"n": {"type": "integer"}}, "Z": {"n": {"type": "integer"}}},
                 {"go": act("P", params={"n": {"type": "integer"}, **dict(extra)}, effects=[{"set": {"target.n": "params.n"}}]),
                  "finish": act("P", **end)}, {"P": {"new": "go", "open": "finish"}},
                 [{"id": "small", "on": "P", "check": "target.state != 'end' or target.n < 500"}, *invariants],
                 [{"Q": {"id": "Q-1", "n": 11}}, {"P": {"id": "P-1", "n": 1, "state": "new"}}])


def wider(d: Domain, **kw) -> dict:
    return explore_wider(Harness(d, levels=("model",)), depth=5, known=set(), **kw)


def test_a_move_a_reservation_refuses_too_is_no_break():
    """The gate asks the invariant's guard before the reservation, which alone would refuse the second one."""
    d = world({"Room": {"name": {"type": "string"}}, "Booking": {"vip": {"type": "boolean"}}},
              {"prep": act("Booking", params={"vip": {"type": "boolean"}}, effects=[{"set": {"target.vip": "params.vip"}}]),
               "hold": act("Booking"), "leave": act("Booking")},
              {"Booking": {"new": "prep", "ready": "hold", "held": "leave"}},
              [{"id": "one", "on": "Booking", "check": "target.state != 'held' or target.vip == true or "
                "count(target.room.bookings, b, b.state == 'held' and b.id != target.id) == 0"}],
              [{"Room": {"id": "R-1", "name": "a", "bookings": ["B-1", "B-2"]}},
               *({"Booking": {"id": b, "room": "R-1", "state": "new", "vip": True}} for b in ("B-1", "B-2"))],
              links={"room": {"from": "Booking", "to": "Room", "cardinality": "many-to-one"},
                     "bookings": {"from": "Room", "to": "Booking", "cardinality": "one-to-many"}},
              reservations={"r": {"on": "Booking", "key": "target.room", "while_in": ["held"], "capacity": 1}})
    assert not broken(d)
    without = d.model_copy(update={"reservations": {}, "invariants": [i.model_copy(update={"scope": s}) for s in ("aggregate", "cross")
                                                                      for i in d.invariants]})
    assert broken(without)                                    # nothing else keeps the two apart


def test_a_result_that_keeps_the_invariant_is_no_break():
    """The guard reads the object as it was, through the store's list, and stops a move whose result is right."""
    d = world({"Store": {"name": {"type": "string"}}, "P": {"n": {"type": "integer"}, "off": {"type": "boolean"}}},
              {"open": act("P", params={"off": {"type": "boolean"}}, effects=[{"set": {"target.off": "params.off"}}]),
               "put": act("P", params={"n": {"type": "integer"}}, effects=[{"set": {"target.n": "params.n"}}])},
              {"P": {"new": "open", "open": "put"}},
              [{"id": "same", "on": "P", "check": "target.off == true or all(target.store.items, p, p.n == target.n)"}],
              [{"Store": {"id": "S-1", "name": "a", "items": ["P-1"]}},
               {"P": {"id": "P-1", "n": 1, "off": True, "state": "new", "store": "S-1"}}],
              links={"store": {"from": "P", "to": "Store", "cardinality": "many-to-one"},
                     "items": {"from": "Store", "to": "P", "cardinality": "one-to-many"}})
    assert wider(d)["counterexample"] is None


def test_an_approval_with_a_note_is_completed():
    d = sized(params={"note": {"type": "string"}}, effects=[{"set": {"target.note": "params.note"}}], actor=["clerk", "boss"], approvals={"from_each": ["clerk", "boss"]})
    d = d.model_copy(update={"invariants": [i.model_copy(update={"scope": "cross"}) for i in d.invariants]})
    found = wider(d)["counterexample"]
    assert found["invariant"] == "small" and [x["outcome"] for x in found["steps"]] == ["ok", "pending", "ok"]


def test_objects_that_read_each_other_are_searched_together():
    d = world({"X": {}, "Y": {}}, {"go_x": act("X"), "go_y": act("Y")}, {"X": {"new": "go_x"}, "Y": {"new": "go_y"}},
              [{"id": "not-both", "on": "X", "check": "target.state != 'end' or target.y.state != 'end'"}],
              [{"X": {"id": "X-1", "state": "new", "y": "Y-1"}}, {"Y": {"id": "Y-1", "state": "new"}}],
              links={"y": {"from": "X", "to": "Y", "cardinality": "many-to-one"}})
    assert broken(d)[0]["invariant"] == "not-both"


def test_a_world_that_breaks_a_rule_as_declared_is_reported():
    """No action touches the object, so no other check reads the rule on it."""
    d = sized(({"id": "q", "on": "Q", "check": "target.n < 10"},))
    assert [(f["invariant"], f["steps"]) for f in broken(d)] == [("q", [])]


def test_a_search_that_left_an_action_out_is_not_complete():
    assert wider(sized(extra=(("z", {"ref": "Z"}),)))["complete"] is False


def test_very_many_params_stop_at_the_number_of_commands():
    ps = {f"p{k}": {"type": "integer"} for k in range(12)}
    d = world({"P": dict(ps)}, {"fill": act("P", params=ps, effects=[{"set": {f"target.{p}": f"params.{p}" for p in ps}}])},
              {"P": {"new": "fill"}}, [{"id": "i", "on": "P", "check": " and ".join(f"target.{p} >= 0" for p in ps)}],
              [{"P": {"id": "P-1", "state": "new", **dict.fromkeys(ps, 1)}}])
    got = wider(d, max_commands=100)
    assert (got["commands"], got["complete"]) == (100, False)


def test_starting_an_operation_counts_as_a_command():
    ps = {f"p{k}": {"type": "integer"} for k in range(5)}
    d = world({"P": {"n": {"type": "integer"}}},
              {"fill": act("P", actor=["system"], params={"n": {"type": "integer"}}, effects=[{"set": {"target.n": "params.n"}}])},
              {"P": {"new": "fill"}}, [{"id": "i", "on": "P", "check": "target.n >= 0"}], [{"P": {"id": "P-1", "state": "new", "n": 1}}],
              operations={"op": {"description": "o", "actor": ["clerk"], "params": {"t": {"ref": "P"}, **ps}, "steps": [
                  {"do": "fill", "target": "params.t", "params": {"n": " + ".join(f"params.{p}" for p in ps)}}]}})
    got = wider(d, max_commands=100)
    assert 1 < got["states"] <= 101 and got["complete"] is False


@pytest.mark.parametrize("most", range(1, 12))
def test_a_search_cut_short_never_says_it_is_complete(most):
    whole = wider(sized(actor=["boss"]).model_copy(update={"invariants": [i.model_copy(update={"check": "target.n >= 0"})
                                                                         for i in sized().invariants]}))
    assert whole["complete"] and whole["commands"] > 12
    d = sized(actor=["boss"])
    assert wider(d.model_copy(update={"invariants": [i.model_copy(update={"check": "target.n >= 0"}) for i in d.invariants]}),
                 max_commands=most)["complete"] is False


def test_a_policys_invariant_is_named_by_its_id():
    d = sized()
    raw = d.model_dump(by_alias=True, exclude_none=True)
    raw["invariants"][0]["source"] = {"kind": "policy", "ref": "careful"}
    assert broken(Domain.model_validate(raw))[0]["invariant"] == "small"
