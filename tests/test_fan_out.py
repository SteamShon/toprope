"""Fan-out steps (ADR-0066 §3): a step with `for_each` is taken once for each item of a set read
when the step is reached, keyed per item, so a resumed run writes no item twice."""
import os

import pytest
from pydantic import ValidationError

from toprope.decl import Domain, validate_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.model import SYSTEM
from toprope.semantics.types import Actor, Command
from toprope.store import MemoryEventStore


def recall_domain() -> dict:
    """A product recall: once approved, the lot is pulled from every store that stocked it."""
    return {
        "domain": "shelf-recall", "version": 1,
        "purpose": {"problem": "A recalled lot comes off the shelf in every store that stocked it."},
        "roles": ["quality"],
        "objects": {
            "Recall": {"properties": {"state": {"enum": ["open", "approved"]}}},
            "Store": {"properties": {"state": {"enum": ["stocked", "pulled"]}}},
        },
        "links": {"stocked": {"from": "Store", "to": "Recall", "cardinality": "many-to-one"}},
        "actions": {
            "approve_pull": {"description": "Approve the pull.", "actor": ["system"], "target": "Recall"},
            "pull_lot": {"description": "Take the lot off this store's shelf.", "actor": ["system"], "target": "Store"},
        },
        "transitions": {
            "Recall": {"field": "state", "matrix": {"open": {"approve_pull": "approved"},
                                                    "approved": {"approve_pull": {"deny": "Already approved."}}}},
            "Store": {"field": "state", "matrix": {"stocked": {"pull_lot": "pulled"},
                                                   "pulled": {"pull_lot": {"deny": "Already pulled."}}}},
        },
        "operations": {"pull_from_shelves": {
            "description": "Approve the pull, then pull the lot in each store that stocked it.",
            "actor": ["quality"], "params": {"recall": {"ref": "Recall"}},
            "steps": [{"do": "approve_pull", "target": "params.recall"},
                      {"do": "pull_lot", "for_each": "referrers('stocked')", "from": "params.recall",
                       "target": "item"}]}},
        "world": {"fixtures": [
            {"Recall": {"id": "R-1", "state": "open"}}, {"Recall": {"id": "R-2", "state": "open"}},
            {"Store": {"id": "S-1", "state": "stocked", "stocked": "R-1"}},
            {"Store": {"id": "S-2", "state": "stocked", "stocked": "R-1"}},
            {"Store": {"id": "S-3", "state": "stocked", "stocked": "R-2"}},
        ]},
    }


def execution(raw: dict | None = None) -> Execution:
    ex = Execution(Domain.model_validate(raw or recall_domain()), MemoryEventStore(),
                   StaticIdentity({"q": Caller(Actor("quinn", "person", ("quality",)))}))
    ex.seed_world()
    return ex


def test_a_fan_out_step_is_taken_for_each_item_and_keyed_per_item():
    ex = execution()
    out = ex.run_operation("q", "pull_from_shelves", {"recall": "R-1"}, "r1")
    assert [(o["action"], o.get("item"), o["status"]) for o in out] == [
        ("approve_pull", None, "ok"), ("pull_lot", "S-1", "ok"), ("pull_lot", "S-2", "ok")]
    assert [ex.state(s)["state"] for s in ("S-1", "S-2", "S-3")] == ["pulled", "pulled", "stocked"]


def test_a_resumed_run_writes_no_item_twice():
    ex = execution()
    ex._model.execute(Command(SYSTEM, "pull_lot", "S-2", {}, "elsewhere"))    # pulled outside the run
    first = ex.run_operation("q", "pull_from_shelves", {"recall": "R-1"}, "r1")
    assert [(o.get("item"), o["status"], o["code"]) for o in first][-1] == ("S-2", "denied", "matrix")   # it stops
    again = ex.run_operation("q", "pull_from_shelves", {"recall": "R-1"}, "r1")
    assert [(o.get("item"), o["status"]) for o in again][:2] == [(None, "ok"), ("S-1", "ok")]
    assert len(ex.history("S-1")) == 2                     # seeded, pulled: once


def test_an_empty_set_passes_the_step():
    raw = recall_domain()
    raw["world"]["fixtures"] = [f for f in raw["world"]["fixtures"] if "Store" not in f]
    out = execution(raw).run_operation("q", "pull_from_shelves", {"recall": "R-1"}, "r1")
    assert [(o["action"], o["status"]) for o in out] == [("approve_pull", "ok")]


def test_a_from_that_names_no_object_refuses_the_step():
    ex = execution()
    out = ex.run_operation("q", "pull_from_shelves", {"recall": "R-9"}, "r1")
    assert out[-1]["code"] in ("not-found", "invalid-command")


def test_the_shape_of_a_fan_out_step_is_checked():
    raw = recall_domain()
    del raw["operations"]["pull_from_shelves"]["steps"][1]["from"]
    with pytest.raises(ValidationError, match="`for_each` and `from` go together"):
        Domain.model_validate(raw)
    raw = recall_domain()
    raw["operations"]["pull_from_shelves"]["steps"][0]["target"] = "item"
    issues = {(i.code, i.where) for i in validate_domain(Domain.model_validate(raw))}
    assert ("unknown-root", "operations.pull_from_shelves.steps[0].target") in issues
    assert not [i for i in validate_domain(Domain.model_validate(recall_domain()))
                if i.where.startswith("operations.")]


def test_the_explorer_takes_each_item_as_a_step_it_can_stop_after():
    from toprope.harness import Harness
    raw = recall_domain()
    raw["invariants"] = [{"id": "pulled-everywhere-or-nowhere", "on": "Recall", "scope": "cross",
                          "check": "all(referrers('stocked'), s, s.state == 'pulled') or "
                                   "all(referrers('stocked'), s, s.state == 'stocked')",
                          "reason": "A lot is never on some shelves of a recall and off others."}]
    r = Harness(Domain.model_validate(raw), levels=("model",)).run(explore_examples=50, races=False, mechanical=0)
    found = [f for f in r.findings if f.kind == "exploration"]
    assert found
    steps = found[0].detail["steps"]
    assert any(s.get("item") == "S-1" for s in steps) and not any(s.get("item") == "S-2" for s in steps)


def test_the_tla_export_models_a_fan_out_operation():
    from toprope.tla import export
    e = export(Domain.model_validate(recall_domain()))
    assert "operation pull_from_shelves" not in e.left_out and "OpStep_pull_from_shelves_2" in e.steps


def test_a_from_that_is_not_a_param_naming_one_object_is_left_out():
    from toprope.tla import export
    raw = recall_domain()
    raw["operations"]["pull_from_shelves"]["steps"][1]["from"] = "'R-1'"
    e = export(Domain.model_validate(raw))
    assert "`from` that is not a param" in e.left_out["operation pull_from_shelves"]


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_finds_the_stop_between_two_items_and_the_interpreter_reproduces_it(tmp_path):
    # Before, the operation was left out and TLC checked a model where no store could be pulled.
    from pathlib import Path

    from toprope.tla.tlc import model_check
    raw = recall_domain()
    raw["invariants"] = [{"id": "pulled-everywhere-or-nowhere", "on": "Recall", "scope": "cross",
                          "check": "all(referrers('stocked'), s, s.state == 'pulled') or "
                                   "all(referrers('stocked'), s, s.state == 'stocked')",
                          "reason": "A lot is never on some shelves of a recall and off others."}]
    r = model_check(Domain.model_validate(raw), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"] == "violation" and r["replay"]["reproduced"]
    steps = [(s["action"], s.get("outcome"), s["target"]) for s in r["replay"]["steps"]]
    assert ("pull_lot", "stopped", "S-1") in steps


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_tlc_checks_a_fan_out_that_keeps_its_invariant(tmp_path):
    from pathlib import Path

    from toprope.tla.tlc import model_check
    r = model_check(Domain.model_validate(recall_domain()), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"] == "checked" and not r["partial"] and r["distinct_states"] > 3
