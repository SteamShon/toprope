"""A quantifier over linked objects of which some are not recorded here refuses, rather than speak of
a part (ADR-0077, the first point): the ones left out may be those that break the rule."""
import copy
from datetime import datetime, timezone

import pytest

from toprope.decl import Domain
from toprope.exec import Execution
from toprope.expr import EvalError, evaluate, parse
from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.store import open_store
from toprope.tla import export

NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)
FEW = "At most 3 are raised."
RAW = {
    "domain": "ads", "version": 1, "roles": ["buyer"],
    "objects": {"Account": {"description": "a", "properties": {"name": {"type": "string"}}},
                "Campaign": {"description": "c", "properties": {"raised": {"type": "boolean"}, "seen": {"type": "boolean"}}}},
    "links": {"campaigns": {"from": "Account", "to": "Campaign", "cardinality": "one-to-many"},
              "account": {"from": "Campaign", "to": "Account", "cardinality": "many-to-one"}},
    "actions": {
        "raise_it": {"description": "r", "actor": ["buyer"], "target": "Campaign",
                     "preconditions": [{"id": "few", "reason": FEW,
                                        "check": "count(target.account.campaigns, c, c.raised == true) < 3"}],
                     "effects": [{"set": {"target.raised": True}}]},
        "rename": {"description": "n", "actor": ["buyer"], "target": "Account", "params": {"name": {"type": "string"}},
                   "effects": [{"set": {"target.name": "params.name"}}]},
        "see": {"description": "s", "actor": ["buyer", "system"], "target": "Campaign", "effects": [{"set": {"target.seen": True}}]}},
}


def run(edit=None, known=(1, 2, 3, 4), raised=(1, 2, 3), listed=(1, 2, 3, 4)):
    raw = copy.deepcopy(RAW)
    if edit:
        edit(raw)
    ex = Execution(Domain.model_validate(raw), open_store("memory"),
                   StaticIdentity({"b": Caller(Actor("b", "person", ("buyer",)))}), clock=lambda: NOW)
    ex.seed("Account", {"id": "A", "name": "Main", "campaigns": [f"C-{i}" if i < 7 else i for i in listed]})
    for i in known:
        ex.seed("Campaign", {"id": f"C-{i}", "account": "A", "raised": i in raised, "seen": False})
    return ex


def test_a_limit_does_not_pass_because_an_object_is_missing():
    full, part = run(), run(known=(1, 3, 4))                 # C-1, C-2 and C-3 are raised; C-2 is not recorded
    assert full.submit("b", "raise_it", "C-4", {}, "k").code == "few"
    out = part.submit("b", "raise_it", "C-4", {}, "k")
    assert (out.status, out.code) == ("denied", "few") and part.state("C-4")["raised"] is False
    assert FEW in out.reason and "(C-2)" in out.reason and "--sync" in out.reason.split("Fix:")[1]
    part.seed("Campaign", {"id": "C-2", "account": "A", "raised": False, "seen": False})       # recorded now, and not raised
    assert part.submit("b", "raise_it", "C-4", {}, "k2").ok


@pytest.mark.parametrize("check", [
    "count(target.campaigns, c, c.raised == true) == 1", "all(target.campaigns, c, c.raised == true)",
    "any(target.campaigns, c, c.raised == true)", "not any(target.campaigns, c, c.raised == false)"])
def test_every_quantifier_refuses_whatever_the_recorded_ones_say(check):
    from toprope.semantics.interpreter import ObjectView
    for ids, says in ((["C-1"], True), (["C-1", "C-9"], None), (["C-9", "C-1"], None), (["C-1", "A"], None)):
        ex = run(known=(1,), raised=(1,))
        d, lookup = ex.d, ex._model.lookup
        env = ex._model.interp._env(ObjectView(d, "Account", {"id": "A", "campaigns": ids}, lookup), None, {})
        if says is None:                                     # not recorded, or an object of another type
            with pytest.raises(EvalError, match="not recorded"):
                evaluate(parse(check), env)
        else:
            assert evaluate(parse(check), env) is says
        assert evaluate(parse("count(target.campaigns) == 1"), env) is True      # as before: the recorded ones


def test_a_rule_and_an_invariant_say_so_too():
    def rule(raw):
        raw["rules"] = {"quiet": {"on": "Account.name", "reason": "None is raised.",
                                  "requires": {"check": "all(target.campaigns, c, c.raised == false)"}}}

    def invariant(raw):
        raw["invariants"] = [{"id": "quiet", "on": "Account", "reason": "None is raised.",
                              "check": "all(target.campaigns, c, c.raised == false)"}]
    for edit, code in ((rule, "quiet"), (invariant, "invariant-guard")):
        assert run(edit, raised=()).submit("b", "rename", "A", {"name": "x"}, "k").ok
        out = run(edit, known=(1, 2), raised=()).submit("b", "rename", "A", {"name": "x"}, "k")
        assert out.code == code and out.reason.startswith("None is raised. It cannot be told") and "(C-3, C-4)" in out.reason


def test_the_objects_are_not_named_to_one_who_may_not_read_them():
    ex = run(known=(1, 3, 4))
    for hidden in ("Campaign", "Account"):                   # the ones missing, or the one whose list names them
        ex.may_read = lambda obj, prop, c, h=hidden: obj != h
        assert "C-2" not in (r := ex.submit("b", "raise_it", "C-4", {}, hidden).reason) and "not recorded" in r


def test_what_may_be_done_now_says_why():
    ex = run(known=(1, 3, 4))
    why = ex._model.interp.action_options("Campaign", ex.state("C-4"), Actor("b", "person", ("buyer",)), ex._model.lookup)
    assert why["raise_it"][0] == "few" and "(C-2)" in why["raise_it"][1]


def test_a_reaction_that_cannot_be_decided_does_not_run_and_is_noted():
    def react(raw):
        raw["reactions"] = {"tell": {"on": "Account", "do": "see", "to": "campaigns",
                                     "when": "new.name == 'x' and all(new.campaigns, c, c.raised == false)"}}
    ex = run(react, raised=())
    assert ex.submit("b", "rename", "A", {"name": "x"}, "k").ok and ex.state("C-1")["seen"] is True
    ex = run(react, known=(1, 2, 3), raised=())
    assert ex.submit("b", "rename", "A", {"name": "x"}, "k").ok and ex.state("C-1")["seen"] is False
    note, = [a for a in ex.store.read_attempts("A") if a.type == "ReactionUndecided"]
    assert note.payload["reaction"] == "tell" and note.payload["missing"] == "Campaign"
    assert "C-4" not in str(note.payload)                    # who may read the note may not read the campaigns


def test_a_held_reaction_waits_until_it_can_be_told():
    def react(raw):
        raw["reactions"] = {"tell": {"on": "Account", "do": "see", "to": "campaigns",
                                     "when": "all(new.campaigns, c, c.raised == false)"}}
    ex = run(react, known=(1, 2, 3), raised=())
    ex.services = {}                                         # a process that can make the calls
    ex._note_held("ReactionHeld", "tell", "A", "C-1", "k-held", code="unknown", at=99)
    ex._noted = []
    assert [(r["status"], r["code"]) for r in ex.retry_held()] == [("held", "not-recorded")]
    ex.seed("Campaign", {"id": "C-4", "account": "A", "raised": False, "seen": False})
    assert [r["status"] for r in ex.retry_held()] == ["ok"] and ex.state("C-1")["seen"] is True


def test_an_id_that_is_no_string_and_one_listed_twice():
    out = run(known=(4,), listed=(7, 3, 3, 4)).submit("b", "raise_it", "C-4", {}, "k")
    assert out.code == "few" and "(7, C-3)" in out.reason


def test_a_changed_rule_is_compared_on_the_objects_the_examples_have():
    from toprope.check.loosened import loosened

    def limit(n):
        raw = copy.deepcopy(RAW)
        raw["actions"]["raise_it"]["params"] = {"amount": {"type": "integer"}}
        raw["actions"]["raise_it"]["preconditions"][0]["check"] = \
            f"params.amount <= {n} and count(target.account.campaigns, c, c.raised == true) < 3"
        raw["world"] = {"fixtures": [{"Account": {"id": "A", "name": "n", "campaigns": ["C-1", "C-9"]}},
                                     {"Campaign": {"id": "C-1", "account": "A", "raised": False, "seen": False}}]}
        return Domain.model_validate(raw)
    (kind, _, says), = loosened(limit(1500), limit(150))
    assert kind == "warning" and "now lets through" in says


def test_an_effect_that_cannot_be_told_names_what_is_missing():
    def counted(raw):
        raw["objects"]["Account"]["properties"]["n"] = {"type": "integer"}
        raw["actions"]["rename"]["effects"].append({"set": {"target.n": "count(target.campaigns, c, true)"}})
    out = run(counted, known=(1, 2, 3)).submit("b", "rename", "A", {"name": "x"}, "k")
    assert out.code == "effect-error" and "(C-4)" in out.reason


def test_the_joint_model_refuses_as_the_gate_does():
    raw = copy.deepcopy(RAW)
    raw["actions"]["raise_it"]["preconditions"] = []
    raw["invariants"] = [{"id": "few", "on": "Account", "scope": "cross", "reason": FEW,
                          "check": "count(target.campaigns, c, c.raised == true) < 3 and count(target.campaigns) > 0"}]
    raw["world"] = {"fixtures": [{"Account": {"id": "A", "campaigns": ["C-1"]}}, {"Campaign": {"id": "C-1", "account": "A"}}]}
    m = export(Domain.model_validate(raw)).module
    assert "LinkWhole(obj, Ids_Campaign, Get(o, \"campaigns\"))" in m
    raw["links"]["partners"] = {"from": "Account", "to": "Account", "cardinality": "many-to-many"}
    raw["invariants"][0]["check"] = "all(target.partners, a, all(a.campaigns, c, c.raised == true))"
    e = export(Domain.model_validate(raw))                # a link of a bound item refuses in the same way
    assert e.left_out == {} and 'OpAll(LinkWhole(obj, Ids_Campaign, Attr(q_a_0, "campaigns")), ' in e.module
    assert 'OpCountP(LinkWhole(obj, Ids_Campaign, Get(o, "campaigns"))' in m and 'OpCount(LinkMany(obj, Ids_Campaign, Get(o, "campaigns")))' in m
