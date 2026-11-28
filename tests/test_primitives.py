"""ADR-0059's check-language primitives: quantifiers over a list, `referrers()`, list comparison
and time below a day; and their validation. (TLC leaves them out by name, as it does any
function it cannot model: `toprope.tla`.)"""
from datetime import datetime, timezone

import pytest

from toprope.decl import Domain, validate_domain
from toprope.exec import Execution
from toprope.expr import Env, EvalError, evaluate, parse, paths_read
from toprope.identity import Caller, StaticIdentity
from toprope.semantics import Actor
from toprope.store import open_store

NOW = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)


def ev(src, **roots):
    return evaluate(parse(src), Env({"target": None, "actor": None, "params": {}, "new": None, **roots},
                                    clock=lambda: NOW))


SOURCES = {"sources": [{"state": "healthy"}, {"state": "broken"}]}


def test_quantifiers_over_a_list():
    assert ev("all(target.sources, s, s.state == 'healthy')", target=SOURCES) is False
    assert ev("any(target.sources, s, s.state == 'broken')", target=SOURCES) is True
    assert ev("count(target.sources, s, s.state == 'healthy')", target=SOURCES) == 1
    assert ev("count(target.sources)", target=SOURCES) == 2                       # the one-argument count stays


def test_an_empty_list_gives_true_false_and_zero():
    t = {"sources": []}
    assert ev("all(target.sources, s, s.state == 'healthy')", target=t) is True
    assert ev("any(target.sources, s, s.state == 'healthy')", target=t) is False
    assert ev("count(target.sources, s, s.state == 'healthy')", target=t) == 0


@pytest.mark.parametrize("src, why", [
    ("all(target.missing, s, s.ok)", "expects a list"),               # null list: fail closed
    ("all(target.sources, s, s.state)", "not a boolean"),             # the predicate is not a boolean
    ("all(target.sources, target, true)", "already a name"),          # binds a root
    ("all(target.sources, s.x, true)", "bare name"),                  # not a bare name
])
def test_a_quantifier_fails_closed(src, why):
    with pytest.raises(EvalError, match=why):
        ev(src, target=SOURCES)


def test_a_bound_name_is_not_a_path_the_expression_reads():
    assert {p.dotted() for p in paths_read(parse("all(target.sources, s, s.state == target.want)"))} == \
        {"target.sources", "target.want"}


def test_list_comparison_and_time_below_a_day():
    assert ev("subset(['a'], ['a', 'b'])") is True and ev("subset(['c'], ['a'])") is False
    assert ev("same([2, 1], [1, 2])") is True and ev("same([1], [1, 2])") is False
    t = {"at": "2026-11-28T10:30:00+00:00"}
    assert ev("hours_since(target.at)", target=t) == 1.5
    assert ev("minutes_since(target.at)", target=t) == 90
    with pytest.raises(EvalError):
        ev("subset(target.none, ['a'])", target={})


DOMAIN = {
    "domain": "data", "version": 1, "roles": ["engineer"],
    "objects": {
        "Table": {"description": "t", "properties": {"state": {"enum": ["healthy", "broken"]}}},
        "Segment": {"description": "s", "properties": {"stage": {"enum": ["draft", "published"]}}}},
    "links": {"reads": {"from": "Segment", "to": "Table", "cardinality": "many-to-many"}},
    "transitions": {
        "Table": {"field": "state", "initial": "healthy", "matrix": {
            "healthy": {"retire_table": "healthy"}, "broken": {"retire_table": "broken"}}},
        "Segment": {"field": "stage", "initial": "draft", "matrix": {
            "draft": {"publish_segment": "published"}, "published": {"publish_segment": "n/a"}}}},
    "actions": {
        "retire_table": {"description": "r", "actor": ["engineer"], "target": "Table",
                         "preconditions": [{"id": "unused", "reason": "Published segments still read it.",
                                            "check": "count(referrers('reads'), s, s.stage == 'published') == 0"}]},
        "publish_segment": {"description": "p", "actor": ["engineer"], "target": "Segment",
                            "preconditions": [{"id": "sources-healthy", "reason": "A source is broken.",
                                               "check": "count(target.reads) > 0 and "
                                                        "all(target.reads, t, t.state == 'healthy')"}]}},
}


def run(seed):
    ex = Execution(Domain.model_validate(DOMAIN), open_store("memory"),
                   StaticIdentity({"e": Caller(Actor("e", "person", ("engineer",)))}), clock=lambda: NOW)
    for obj, data in seed:
        ex.seed(obj, data)
    return ex


def test_a_segment_publishes_only_when_every_source_is_healthy():
    ex = run([("Table", {"id": "T1", "state": "healthy"}), ("Table", {"id": "T2", "state": "broken"}),
              ("Segment", {"id": "S1", "stage": "draft", "reads": ["T1", "T2"]}),
              ("Segment", {"id": "S2", "stage": "draft", "reads": ["T1"]})])
    out = ex.submit("e", "publish_segment", "S1", {}, "k1")
    assert not out.ok and "sources-healthy" in out.code + str(out.reason)
    assert ex.submit("e", "publish_segment", "S2", {}, "k2").ok


def test_referrers_reads_the_objects_that_point_here():
    ex = run([("Table", {"id": "T1", "state": "healthy"}), ("Table", {"id": "T3", "state": "healthy"}),
              ("Segment", {"id": "S1", "stage": "published", "reads": ["T1"]})])
    out = ex.submit("e", "retire_table", "T1", {}, "k1")
    assert not out.ok and "unused" in out.code + str(out.reason)
    assert ex.submit("e", "retire_table", "T3", {}, "k2").ok


def issues(raw):
    return {(i.code, i.where) for i in validate_domain(Domain.model_validate(raw)) if i.severity == "error"}


def with_check(action, check):
    import copy
    raw = copy.deepcopy(DOMAIN)
    raw["actions"][action]["preconditions"][0]["check"] = check
    return raw


def test_the_declaration_is_checked_for_the_primitives():
    assert issues(DOMAIN) == set()
    assert ("unknown-path", "actions.publish_segment.preconditions.sources-healthy") in issues(
        with_check("publish_segment", "all(target.reads, t, t.colour == 'x')"))         # Table has no colour
    assert ("unknown-link", "actions.retire_table.preconditions.unused") in issues(
        with_check("retire_table", "count(referrers('nope')) == 0"))
    assert ("unknown-link", "actions.publish_segment.preconditions.sources-healthy") in issues(
        with_check("publish_segment", "count(referrers('reads')) == 0"))               # reads points to Table
    assert ("bad-quantifier", "actions.publish_segment.preconditions.sources-healthy") in issues(
        with_check("publish_segment", "all(target.reads, target, true)"))


def test_an_invariant_may_not_read_referrers():
    import copy
    raw = copy.deepcopy(DOMAIN)
    raw["invariants"] = [{"id": "x", "on": "Table", "check": "count(referrers('reads')) >= 0", "reason": "r"}]
    assert ("referrers-in-invariant", "invariants.x") in {(i.code, i.where[:12]) for i in
                                                          validate_domain(Domain.model_validate(raw))}

