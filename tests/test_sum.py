"""`sum(XS, x, E)` and `sum(XS, x, E, P)` in a rule (ADR-0077)."""
import copy
import random
from datetime import datetime, timezone
from fractions import Fraction

import pytest

from toprope.decl import Domain, validate_domain
from toprope.exec import Execution
from toprope.expr import Env, EvalError, evaluate, parse, paths_read
from toprope.expr.text import unparse
from toprope.harness import run_harness
from toprope.harness.mutants import mutants, run_mutants
from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.store import open_store
from toprope.tla import export

NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)
DAY = "The raises of one day add up to at most 700."
TOTAL = "sum(target.account.campaigns, c, c.budget - c.morning)"
RAW = {
    "domain": "ads", "version": 1, "roles": ["buyer"],
    "objects": {"Account": {"description": "a", "properties": {"name": {"type": "string"}}},
                "Campaign": {"description": "c", "properties": {"budget": {"type": "integer"}, "morning": {"type": "integer"}}}},
    "links": {"campaigns": {"from": "Account", "to": "Campaign", "cardinality": "one-to-many"},
              "account": {"from": "Campaign", "to": "Account", "cardinality": "many-to-one"}},
    "actions": {"raise_it": {
        "description": "r", "actor": ["buyer"], "target": "Campaign", "params": {"change": {"type": "integer"}},
        "preconditions": [{"id": "day", "reason": DAY, "check": f"params.change <= 0 or {TOTAL} + params.change <= 700"}],
        "effects": [{"set": {"target.budget": "target.budget + params.change"}}]}},
    "world": {"fixtures": [{"Account": {"id": "A", "name": "n", "campaigns": ["C-1", "C-2"]}},
                           {"Campaign": {"id": "C-1", "account": "A", "budget": 1000, "morning": 1000}},
                           {"Campaign": {"id": "C-2", "account": "A", "budget": 600, "morning": 500}}]},
}


def ev(src, **target):
    return evaluate(parse(src), Env({"target": target, "actor": None, "params": {}, "new": None}))


def domain(edit=None):
    raw = copy.deepcopy(RAW)
    if edit:
        edit(raw)
    return Domain.model_validate(raw)


def run(edit=None):
    ex = Execution(domain(edit), open_store("memory"),
                   StaticIdentity({"b": Caller(Actor("b", "person", ("buyer",)))}), clock=lambda: NOW)
    ex.seed_world()
    return ex


def test_it_adds_every_item_or_those_where_the_predicate_holds():
    xs = [{"n": 3, "on": True}, {"n": 4, "on": False}, {"n": -1, "on": True}]
    assert ev("sum(target.xs, x, x.n)", xs=xs) == 6 and ev("sum(target.xs, x, x.n * 2, x.on)", xs=xs) == 4
    assert ev("sum(target.xs, x, x.n)", xs=[]) == 0
    assert isinstance(ev("sum(target.xs, x, x.n)", xs=xs), int)
    assert ev("sum(target.xs, x, x.n) <= 0.3", xs=[{"n": 0.1}, {"n": 0.2}]) is True             # as written
    assert ev("sum(target.xs, x, x.n, x.on)", xs=[{"n": None, "on": False}, {"n": 2, "on": True}]) == 2


@pytest.mark.parametrize("src, xs, why", [
    ("sum(target.none, x, x.n)", [], "expects a list"), ("sum(target.xs, x, x.n)", [{"n": 1}, {}], "NoneType, not a number"),
    ("sum(target.xs, x, x.n)", [{"n": True}], "bool, not a number"), ("sum(target.xs, x, x.n)", [{"n": "1"}], "str, not a number"),
    ("sum(target.xs, x, x.n)", [{"n": float("nan")}], "nan, not a number"),
    ("sum(target.xs, x, x.n, x.on)", [{"n": 1}], "not a boolean"), ("sum(target.xs, target, 1)", [], "already a name"),
    ("sum(target.xs, x.n, 1)", [], "bare name"), ("sum(target.xs)", [], "unknown function")])
def test_it_fails_closed(src, xs, why):
    with pytest.raises(EvalError, match=why):
        ev(src, xs=xs)


def test_an_object_the_list_names_twice_is_added_once_and_one_not_recorded_refuses():
    def twice(raw):
        raw["world"]["fixtures"][0]["Account"]["campaigns"] = ["C-1", "C-2", "C-2"]
    assert run(twice).submit("b", "raise_it", "C-1", {"change": 600}, "k").ok

    def gone(raw):
        raw["world"]["fixtures"][0]["Account"]["campaigns"] = ["C-1", "C-2", "C-3"]
    out = run(gone).submit("b", "raise_it", "C-1", {"change": 1}, "k")
    assert out.code == "day" and "(C-3)" in out.reason


def test_the_total_is_kept_whatever_is_asked():
    """Random calls on both campaigns: what passes is exactly what fits, and the total never passes the limit."""
    rnd = random.Random(7)
    ex = run()
    for k in range(300):
        cid, change = rnd.choice(["C-1", "C-2"]), rnd.randint(-300, 500)
        total = sum(ex.state(c)["budget"] - ex.state(c)["morning"] for c in ("C-1", "C-2"))
        assert ex.submit("b", "raise_it", cid, {"change": change}, f"k{k}").ok is (change <= 0 or total + change <= 700)


def test_the_refusal_shows_the_sum_to_one_who_may_read_all_of_it():
    ex = run()
    says = ex.submit("b", "raise_it", "C-1", {"change": 601}, "k").reason
    assert f"{TOTAL} is 100" in says and "ObjectView" not in says
    for hidden in (("Campaign", "morning"), ("Campaign", None), ("Account", None)):
        ex.may_read = lambda obj, prop, c, h=hidden: (obj, prop) != h
        assert "is 100" not in ex.submit("b", "raise_it", "C-1", {"change": 601}, str(hidden)).reason


def test_the_declaration_check_reads_it():
    def with_check(check):
        return domain(lambda raw: raw["actions"]["raise_it"]["preconditions"][0].update(check=check))
    issues = lambda d: {(i.code, i.severity) for i in validate_domain(d)}                      # noqa: E731
    assert issues(domain()) == set()
    assert ("unknown-path", "error") in issues(with_check("sum(target.account.campaigns, c, c.nope) < 1"))
    assert ("unknown-path", "error") in issues(with_check("sum(target.account.campaigns, c, c.budget, c.nope) < 1"))
    for bad in ("sum(target.account.campaigns)", "sum(target.account.campaigns, c.budget, 1) < 1"):
        assert ("bad-quantifier", "error") in issues(with_check(bad))
    assert issues(with_check("sum(target.account.campaigns, c, c.morning) < 1")) == {("sum-never-moves", "warning")}
    assert {p.dotted() for p in paths_read(parse("sum(target.xs, x, x.n + target.a, x.b == params.c)"))} == \
        {"target.xs", "target.a", "params.c"}


@pytest.mark.parametrize("src", [
    "a.x <= 1 or not (b.y == 'it''s' and c.z in [1, 2.5, null])".replace("''", "\\'"), "(a.x - (b.x - 1)) * -2 != 3", "a.x not in ['q']",
    "a.x - b.x - 1 < 0.0000001", "(not a.x) == true", "sum(a.xs, x, x.n * (1 + x.m), x.on or x.off) > 0"])
def test_an_expression_written_out_reads_back_the_same(src):
    assert parse(unparse(parse(src))) == parse(src)


def test_the_harness_tries_the_limit_and_says_when_it_cannot():
    r = run_harness(domain())
    assert r.ok and not [w for w in r.warnings if w.kind == "limit"]
    found = run_mutants(domain())
    assert "short-sum:raise_it.day" in {m["mutant"] for m in found["killed"]}

    def alone(raw):                                          # C-2 is not raised, so leaving it out changes nothing
        raw["world"]["fixtures"][2]["Campaign"]["budget"] = 500
    assert "short-sum:raise_it.day" in {m["mutant"] for m in run_mutants(domain(alone))["survived"]}

    def step(raw):                                           # another rule stops every raise long before the limit
        raw["actions"]["raise_it"]["preconditions"].insert(0, {"id": "step", "check": "params.change <= 50", "reason": "s"})
    w, = [w for w in run_harness(domain(step)).warnings if w.kind == "limit"]
    assert w.detail["precondition"] == "raise_it.day" and "nothing it refuses" in w.detail["reason"]
    assert [m.id for m in mutants(domain(step))].count("short-sum:raise_it.day") == 1


def test_a_model_of_whole_numbers_adds_and_a_larger_one_is_left_out():
    def joint(raw):
        raw["actions"]["raise_it"]["preconditions"] = []
        raw["invariants"] = [{"id": "day", "on": "Account", "scope": "cross", "reason": DAY,
                              "check": "sum(target.campaigns, c, c.budget - c.morning, c.budget > 0) <= 700"}]
    e = export(domain(joint))
    assert "OpSum(LinkWhole(obj, Get(o, \"campaigns\"), Ids_Campaign), LAMBDA q_c_0 : OpSub(" in e.module
    assert "invariant day" not in e.left_out

    def won(raw):
        joint(raw)
        raw["invariants"][0]["check"] = raw["invariants"][0]["check"].replace("700", "3000000000")
    assert "3000000000" in str(export(domain(won)).left_out["invariant day"])


def test_a_read_back_does_not_take_it():
    from toprope.proxy import decide_done
    says = decide_done(parse("sum(answer.xs, x, x.n) == 1"), {"answer": {"xs": [{"n": 1}]}, "params": {}})
    assert says not in (True, False) and "sum()" in says
