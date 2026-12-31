"""Each invariant checked alone, on the part of the declaration it depends on (`tla/cut.py`): TLC's answer where the
whole has too many states, and the same answer."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain
from toprope.tla import export
from toprope.tla.cut import cut, cuts

ROOT = Path(__file__).resolve().parents[1]
tlc = pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
NO = {"deny": "No."}


def desk(guard: str = "target.checked == true", **more) -> Domain:
    """A ticket is closed once checked. Views are counted without end, and a badge has nothing to do with tickets."""
    act = lambda target, **k: {"description": "d", "actor": ["clerk"], "target": target, **k}          # noqa: E731
    raw = {
        "domain": "desk", "version": 1, "purpose": {"problem": "x"}, "roles": ["clerk"],
        "objects": {"Ticket": {"description": "t", "properties": {
            "state": {"enum": ["open", "closed"]}, "checked": {"type": "boolean"}, "views": {"type": "integer"}, "note": {"type": "integer"}}},
            "Badge": {"description": "b", "properties": {"state": {"enum": ["on", "off"]}, "views": {"type": "integer"}}}},
        "actions": {"view": act("Ticket", effects=[{"set": {"target.views": "target.views + 1"}}]),
                    "check": act("Ticket", params={"note": {"type": "integer"}},
                                 effects=[{"set": {"target.checked": True, "target.note": "params.note"}}]),
                    "close": act("Ticket", preconditions=[{"id": "checked", "check": guard, "reason": "Check it first."}]),
                    "switch": act("Badge")},
        "transitions": {"Ticket": {"field": "state", "initial": "open", "matrix": {
            "open": {"view": "open", "check": "open", "close": "closed"}, "closed": {"view": "closed", "check": NO, "close": NO}}},
            "Badge": {"field": "state", "initial": "on", "matrix": {"on": {"switch": "off"}, "off": {"switch": "on"}}}},
        "invariants": [{"id": "closed-is-checked", "on": "Ticket", "scope": "cross", "reason": "Closed unchecked.",
                        "check": "target.state != 'closed' or target.checked == true"}],
        "world": {"fixtures": [{"Ticket": {"id": "T-1", "state": "open", "checked": False, "views": 0, "note": 0}},
                               {"Badge": {"id": "B-1", "state": "on", "views": 0}}]}, **more}
    return Domain.model_validate(raw)


def alone(d: Domain, inv: str) -> Domain:
    return cut(d, next(i for i in d.invariants if i.id == inv))


def test_the_part_holds_what_the_invariant_depends_on_and_no_more():
    x = alone(desk(), "closed-is-checked")
    assert set(x.actions) == {"view", "check", "close"}                   # `view` has a cell in the stage's matrix
    assert x.actions["view"].effects == [] and x.actions["check"].effects[0].set == {"target.checked": True}
    assert set(alone(desk("target.views >= 0"), "closed-is-checked").actions["view"].effects[0].set) == {"target.views"}


def test_what_a_guard_reads_through_a_link_is_kept():
    d = desk("target.badge.state == 'on'", links={"badge": {"from": "Ticket", "to": "Badge", "cardinality": "many-to-one"}})
    assert "switch" in alone(d, "closed-is-checked").actions and "switch" not in alone(desk(), "closed-is-checked").actions


def test_a_refused_step_stops_the_ones_after_it_so_an_operation_is_kept_whole():
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    for a in ("switch", "close"):
        raw["actions"][a]["actor"].append("system")
    raw["operations"] = {"end": {"description": "o", "actor": ["clerk"], "params": {"b": {"ref": "Badge"}, "t": {"ref": "Ticket"}},
                                 "steps": [{"do": "switch", "target": "params.b"}, {"do": "close", "target": "params.t"}]}}
    x = alone(Domain.model_validate(raw), "closed-is-checked")
    assert set(x.operations) == {"end"} and "switch" in x.actions


def test_an_effect_that_may_fail_is_kept():
    """It refuses the action, so what it reads decides the move."""
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    raw["actions"]["check"]["effects"][0]["set"]["target.note"] = "count(target.views)"
    assert "target.note" in alone(Domain.model_validate(raw), "closed-is-checked").actions["check"].effects[0].set


def test_nothing_is_cut_where_the_number_of_moves_counts():
    d = desk()
    within = d.invariants[0].model_copy(update={"within": 2})
    assert set(cut(d, within).actions) == set(d.actions)


def test_a_declaration_whose_every_invariant_needs_all_of_it_is_not_split():
    assert cuts(load_domain(ROOT / "examples" / "two-stores" / "two-stores.domain.yaml")) == []


def test_the_part_has_the_people_of_the_whole():
    d = load_domain(ROOT / "examples" / "recall" / "recall.domain.yaml")
    x = cut(d, d.invariants[0]).model_copy(update={"actions": {}, "operations": {}})
    assert export(x, whole=d).actors == export(d).actors


def check(d: Domain, out, seconds: float, monkeypatch) -> dict:
    from toprope.tla import tlc as module
    monkeypatch.setattr(module, "BOUND", 3000)
    monkeypatch.setattr(module, "export", lambda x, whole=None: export(x, bound=3000, whole=whole))
    return module.model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), out, "t", seconds)


@tlc
def test_a_number_without_end_no_longer_stops_the_check(tmp_path, monkeypatch):
    r = check(desk(), tmp_path, 60, monkeypatch)
    assert r["judged"] == "checked" and r["by_invariant"] == ["switch"] and r["distinct_states"] < 20


@tlc
def test_a_break_found_in_a_part_is_replayed_on_the_whole(tmp_path, monkeypatch):
    d = desk("target.views > 0 or target.checked == true or target.state == 'open'")
    raw = d.model_dump(by_alias=True, exclude_none=True)
    raw["invariants"].insert(0, {"id": "badge", "on": "Badge", "check": "target.views == 0", "reason": "x"})
    r = check(Domain.model_validate(raw), tmp_path, 60, monkeypatch)
    assert r["judged"] == "violation: known" and r["broken"] == ["Inv_closed_is_checked"]
    assert [s["action"] for s in r["replay"]["steps"]] == ["close"]


@tlc
def test_an_invariant_whose_own_part_has_no_end_is_named(tmp_path, monkeypatch):
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    raw["invariants"].append({"id": "counted", "on": "Ticket", "check": "target.views >= 0", "reason": "x"})
    r = check(Domain.model_validate(raw), tmp_path, 60, monkeypatch)
    assert r["judged"].startswith("not checked:") and "on counted (the state bound was reached), each checked alone" in r["judged"]


@pytest.mark.parametrize("link", ["actor", "params", "held-by"])
def test_a_link_is_kept_whatever_its_name(link):
    """`target.actor.state` was taken for the acting person's, and `referrers('held-by')` for two other names."""
    links = {link: {"from": "Ticket", "to": "Badge", "cardinality": "many-to-one"}}
    raw = desk(links=links).model_dump(by_alias=True, exclude_none=True)
    inv = {"id": "x", "scope": "cross", "reason": "r"}
    raw["invariants"] = [{**inv, "on": "Badge", "check": f"count(referrers('{link}'), t, t.state == 'closed') == 0"}]
    assert "close" in alone(Domain.model_validate(raw), "x").actions
    if "-" not in link:
        raw["invariants"] = [{**inv, "on": "Ticket", "check": f"target.{link}.state == 'on'"}]
        assert "switch" in alone(Domain.model_validate(raw), "x").actions


def test_adding_an_optional_param_may_fail_so_it_is_kept():
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    raw["actions"]["close"].update(params={"n": {"type": "integer", "optional": True}}, effects=[{"set": {"target.note": "target.note + params.n"}}])
    assert alone(Domain.model_validate(raw), "closed-is-checked").actions["close"].effects


@tlc
def test_a_rule_still_covers_a_move_whose_effect_was_cut(tmp_path, monkeypatch):
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    raw["roles"].append("boss")
    raw["rules"] = {"notes": {"on": "Ticket.note", "requires": {"roles": ["boss"]}, "reason": "Only the boss sets a note."}}
    raw["actions"]["check"]["actor"].append("boss")
    raw["objects"]["Ticket"]["properties"]["by"] = {"type": "string"}
    raw["actions"]["check"]["effects"][0]["set"] = {"target.by": "actor.role", "target.checked": True, "target.note": "params.note"}
    raw["invariants"] = [{"id": "by-boss", "on": "Ticket", "check": "target.by != 'clerk'", "reason": "r"}]
    assert check(Domain.model_validate(raw), tmp_path, 60, monkeypatch)["judged"] == "checked"


@tlc
def test_a_number_that_grows_past_32_bits_is_not_an_error(tmp_path, monkeypatch):
    raw = desk().model_dump(by_alias=True, exclude_none=True)
    raw["world"]["fixtures"][0]["Ticket"]["views"] = 1
    raw["actions"]["view"]["effects"] = [{"set": {"target.views": "target.views * 2"}}]
    assert check(Domain.model_validate(raw), tmp_path, 60, monkeypatch)["judged"] == "checked"


@tlc
def test_a_part_that_does_not_finish_leaves_time_for_the_others(tmp_path, monkeypatch):
    """The first one took it all, so a break in the second was never looked for."""
    from toprope.tla import tlc as module
    real, given = module._run, []

    def run(d, e, jar, dirp, seconds):
        given.append(seconds)
        return real(d, e, jar, dirp, seconds) if len(given) == 3 else {"verdict": "time"}
    monkeypatch.setattr(module, "_run", run)
    raw = desk("target.note == 0").model_dump(by_alias=True, exclude_none=True)
    raw["invariants"].insert(0, {"id": "counted", "on": "Ticket", "check": "target.views >= 0", "reason": "x"})
    r = check(Domain.model_validate(raw), tmp_path, 60, monkeypatch)
    assert given[1] <= 15 and r["judged"].startswith("violation: ") and r["broken"] == ["Inv_closed_is_checked"]
    assert (tmp_path / r["log"]).read_text().count("is violated")
