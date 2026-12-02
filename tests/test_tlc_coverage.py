"""TLC's verdicts say what they did not check (ADR-0043): a "checked" with a move no reachable
state allows is not a pass, and a world that breaks an invariant as declared is reported as
broken at the start, not as a trace the interpreter cannot replay."""
import os
from pathlib import Path

import pytest

from toprope.decl import Domain
from toprope.tla import export
from toprope.tla.replay import START, judge
from toprope.tla.tlc import never_taken


def shelves(**change) -> dict:
    """Stores pull a lot once its recall is approved."""
    d = {
        "domain": "shelves", "version": 1, "purpose": {"problem": "A lot comes off every shelf of a recall."},
        "roles": ["quality"],
        "objects": {"Recall": {"properties": {"state": {"enum": ["open", "approved"]}}},
                    "Store": {"properties": {"state": {"enum": ["stocked", "pulled"]}}}},
        "links": {"stocked": {"from": "Store", "to": "Recall", "cardinality": "many-to-one", "required": True}},
        "actions": {"approve": {"description": "Approve.", "actor": ["quality"], "target": "Recall"},
                    "pull": {"description": "Pull the lot.", "actor": ["quality"], "target": "Store",
                             "preconditions": [{"id": "approved", "check": "target.stocked.state == 'approved'",
                                                "reason": "Only for an approved recall."}]}},
        "transitions": {
            "Recall": {"field": "state", "matrix": {"open": {"approve": "approved"},
                                                    "approved": {"approve": {"deny": "Already approved."}}}},
            "Store": {"field": "state", "matrix": {"stocked": {"pull": "pulled"},
                                                   "pulled": {"pull": {"deny": "Already pulled."}}}}},
        "invariants": [{"id": "pulled-only-when-approved", "on": "Store", "scope": "cross",
                        "check": "target.state != 'pulled' or target.stocked.state == 'approved'",
                        "reason": "A lot comes off a shelf only for an approved recall."}],
        "world": {"fixtures": [{"Recall": {"id": "R-1", "state": "open"}},
                               {"Store": {"id": "S-1", "state": "stocked", "stocked": "R-1"}}]},
    }
    for path, v in change.items():
        node = d
        *head, last = path.split("__")
        for k in head:
            node = node[k]
        node[last] = v
    return d


def test_an_element_none_of_whose_operators_tlc_took_is_named():
    e = export(Domain.model_validate(shelves()))
    ops = {el: [o for o, x in e.origin.items() if x == el] for el in set(e.origin.values())}
    out = "\n".join(f"<{o} line 1, col 1 to line 1, col 2 of module M>: {0 if el == 'pull' else 3}:{0 if el == 'pull' else 5}"
                    for el, os_ in ops.items() for o in os_)
    assert never_taken(e, out) == ["pull"]
    assert never_taken(e, "no coverage printed") == []


def test_a_world_that_breaks_an_invariant_as_declared_is_broken_at_the_start():
    d = Domain.model_validate(shelves(world__fixtures=[{"Recall": {"id": "R-1", "state": "open"}},
                                                       {"Store": {"id": "S-1", "state": "pulled", "stocked": "R-1"}}]))
    r = judge(d, "Inv_pulled_only_when_approved", [], set())
    assert r["verdict"] == START and r["reproduced"] and r["objects"] == ["S-1"]
    assert judge(Domain.model_validate(shelves()), "Inv_pulled_only_when_approved", [], set())["verdict"] != START


JAR = os.environ.get("TOPROPE_TLC_JAR")


@pytest.mark.skipif(not JAR, reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_does_not_pass_a_model_that_never_takes_a_move(tmp_path):
    # Before, this was "checked" and passed: nothing ever approves, so no store is ever pulled.
    from toprope.tla.tlc import model_check
    d = Domain.model_validate(shelves(transitions__Recall__matrix__open__approve={"deny": "Not yet."}))
    r = model_check(d, Path(JAR), tmp_path, "t")
    assert r["verdict"].startswith("checked, but never took") and r["never_taken"] == ["pull"]
    assert model_check(Domain.model_validate(shelves()), Path(JAR), tmp_path, "u")["verdict"] == "checked"


@pytest.mark.skipif(not JAR, reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_reports_a_world_broken_at_the_start(tmp_path):
    # Before, this was "violation: model mismatch (no invariant or no step to replay)".
    from toprope.tla.tlc import model_check
    d = Domain.model_validate(shelves(world__fixtures=[{"Recall": {"id": "R-1", "state": "open"}},
                                                       {"Store": {"id": "S-1", "state": "pulled", "stocked": "R-1"}}]))
    r = model_check(d, Path(JAR), tmp_path, "t")
    assert r["judged"].startswith("violation: broken at the start (S-1 already breaks pulled-only-when-approved")
