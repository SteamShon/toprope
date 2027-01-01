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


# -- a list that names an object not recorded (ADR-0078) -----------------------------------------
def missing(listed=("S-1", "S-9", "S-2"), how: str = "link") -> tuple[dict, dict]:
    """The recall names its stores itself, in a link to many or a param; S-9 is not recorded."""
    raw, params = recall_domain(), {"recall": "R-1"}
    op, recall = raw["operations"]["pull_from_shelves"], raw["world"]["fixtures"][0]["Recall"]
    raw["links"]["stores"] = {"from": "Recall", "to": "Store", "cardinality": "many-to-many"}
    if how == "link":
        op["steps"][1]["for_each"], recall["stores"] = "target.stores", list(listed)
    else:
        op["steps"][1]["for_each"], params["stores"] = "params.stores", list(listed)
        op["params"]["stores"] = {"ref": "Store", "many": True} if how == "ref" else {"type": "string", "many": True}
    return raw, params


@pytest.mark.parametrize("how", ["link", "ref", "ids"])
@pytest.mark.parametrize("gone", ["S-9", "R-2"])                 # not recorded, or an object of another type
def test_a_step_stops_before_its_first_item_and_names_what_is_missing(how, gone):
    raw, params = missing(("S-1", gone, "S-2"), how)
    ex = execution(raw)
    out = ex.run_operation("q", "pull_from_shelves", params, "r1")
    assert [(o["action"], o["status"], o["code"]) for o in out] == [
        ("approve_pull", "ok", None), ("pull_lot", "rejected", "not-recorded")]
    assert f"a Store ({gone})" in out[-1]["reason"] and "--sync" in out[-1]["reason"].split("Fix:")[1]
    assert [ex.state(s)["state"] for s in ("S-1", "S-2")] == ["stocked", "stocked"]


@pytest.mark.parametrize("how", ["link", "ref", "ids"])
def test_the_same_run_goes_on_once_the_object_is_recorded(how):
    raw, params = missing(how=how)
    ex = execution(raw)
    ex.run_operation("q", "pull_from_shelves", params, "r1")
    ex.seed("Store", {"id": "S-9", "state": "stocked"})
    for _ in range(2):
        out = ex.run_operation("q", "pull_from_shelves", params, "r1")
        assert [(o.get("item"), o["status"]) for o in out] == [(None, "ok"), ("S-1", "ok"), ("S-9", "ok"), ("S-2", "ok")]
    assert [len(ex.history(s)) for s in ("S-1", "S-9", "S-2")] == [2, 2, 2]


def test_a_list_of_words_names_no_objects():
    raw, params = missing(("cold", "dairy"), "ids")
    raw["objects"]["Store"]["properties"]["tag"] = {"type": "string", "optional": True}
    raw["actions"]["tag_it"] = {"description": "Tag a store.", "actor": ["system"], "target": "Store",
                                "params": {"tag": {"type": "string"}}, "effects": [{"set": {"target.tag": "params.tag"}}]}
    raw["transitions"]["Store"]["matrix"]["stocked"]["tag_it"] = "stocked"
    raw["transitions"]["Store"]["matrix"]["pulled"]["tag_it"] = "pulled"
    raw["operations"]["pull_from_shelves"]["steps"][1] |= {"do": "tag_it", "target": "'S-1'", "params": {"tag": "item"}}
    ex = execution(raw)
    assert [o["status"] for o in ex.run_operation("q", "pull_from_shelves", params, "r1")] == ["ok"] * 3
    assert ex.state("S-1")["tag"] == "dairy"


def test_a_run_whose_list_grew_answers_for_what_it_did():
    raw, params = missing(("S-1", "S-2"))
    raw["actions"]["relist"] = {"description": "List the stores.", "actor": ["quality"], "target": "Recall",
                                "params": {"to": {"ref": "Store", "many": True}}, "effects": [{"set": {"target.stores": "params.to"}}]}
    for row in raw["transitions"]["Recall"]["matrix"].items():
        row[1]["relist"] = row[0]
    ex = execution(raw)
    done = [(o.get("item"), o["status"]) for o in ex.run_operation("q", "pull_from_shelves", params, "r1")]
    assert ex.submit("q", "relist", "R-1", {"to": ["S-1", "S-9", "S-2", "S-3"]}, "k").ok
    out = ex.run_operation("q", "pull_from_shelves", params, "r1")       # by a worker that lost the answer
    assert [(o.get("item"), o["status"]) for o in out] == [*done, (None, "rejected")] and out[-1]["code"] == "not-recorded"
    assert ex.state("S-3")["state"] == "stocked"                         # and it takes no more


def test_the_objects_are_not_named_to_one_who_may_not_read_them():
    raw, params = missing()
    ex = execution(raw)
    for hidden in ("Store", "Recall"):
        ex.may_read = lambda obj, prop, c, h=hidden: obj != h
        reason = ex.run_operation("q", "pull_from_shelves", params, hidden + "-run")[-1]["reason"]
        assert "S-9" not in reason
    ex = execution(raw)
    ex.may_read = lambda obj, prop, c: obj != "Store"
    reason = ex.run_operation("q", "pull_from_shelves", params, "r1")[-1]["reason"]
    assert "not recorded here as a Store" in reason and "S-9" not in reason
    raw["objects"]["Recall"]["properties"]["main"] = {"type": "string"}
    raw["world"]["fixtures"][0]["Recall"]["main"] = "S-9"
    raw["operations"]["pull_from_shelves"]["steps"][1]["for_each"] = "[target.main]"
    ex = execution(raw)
    ex.may_read = lambda obj, prop, c: obj != "Recall"                   # the list is read from the recall
    assert "S-9" not in ex.run_operation("q", "pull_from_shelves", params, "r1")[-1]["reason"]


def test_a_reaction_notes_that_it_did_not_reach_an_object():
    raw, _ = missing()
    del raw["operations"]
    raw["actions"]["approve_pull"]["actor"] = ["quality"]
    raw["reactions"] = {"pull": {"on": "Recall", "when": "new.state == 'approved'", "do": "pull_lot", "to": "stores"}}
    ex = execution(raw)
    assert ex.submit("q", "approve_pull", "R-1", {}, "k").ok
    assert [ex.state(s)["state"] for s in ("S-1", "S-2")] == ["pulled", "pulled"]
    note, = [a for a in ex.store.read_attempts("R-1") if a.type == "ReactionUnreached"]
    assert (note.payload["reaction"], note.payload["action"], note.payload["missing"]) == ("pull", "pull_lot", "Store")
    assert "S-9" not in str(note.payload)                        # who may read the note may not read the store
    assert not ex.submit("q", "approve_pull", "R-1", {}, "k2").ok
    assert len([a for a in ex.store.read_attempts("R-1") if a.type == "ReactionUnreached"]) == 1

    raw["world"]["fixtures"][0]["Recall"]["stores"] = ["S-1", "S-2"]
    ex = execution(raw)
    assert ex.submit("q", "approve_pull", "R-1", {}, "k").ok
    assert not [a for a in ex.store.read_attempts("R-1") if a.type == "ReactionUnreached"]


def never_pulled(listed, how="link") -> Domain:
    """Its invariant breaks exactly where the step takes an item: which it must not, if one is missing."""
    raw, _ = missing(listed, how)
    raw["invariants"] = [{"id": "on-the-shelf", "on": "Store", "scope": "cross", "check": "target.state == 'stocked'",
                          "reason": "Only to see whether a store is reached."}]
    return Domain.model_validate(raw)


@pytest.mark.parametrize("listed, taken", [(("S-1", "S-2"), True), (("S-1", "S-9", "S-2"), False), (("S-1", "R-2"), False)])
def test_the_explorer_takes_no_item_of_a_list_with_one_missing(listed, taken):
    from toprope.harness import Harness
    r = Harness(never_pulled(listed), levels=("model",)).run(explore_examples=20, races=False, mechanical=0)
    assert bool([f for f in r.findings if f.kind == "exploration"]) is taken
    said = [w.detail["reason"] for w in r.warnings if w.kind == "fan-out"]       # and says what it did not try
    assert not said if taken else listed[1] in said[0]


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
@pytest.mark.parametrize("listed, taken", [(("S-1", "S-2"), True), (("S-1", "S-9", "S-2"), False), (("S-1", "R-2"), False)])
def test_tlc_takes_no_item_of_a_list_with_one_missing(tmp_path, listed, taken):
    from pathlib import Path

    from toprope.tla.tlc import model_check
    r = model_check(never_pulled(listed), Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"] == "violation" and r["replay"]["reproduced"] if taken else r["judged"].startswith("checked in part")


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
@pytest.mark.parametrize("kind, taken", [("Store", True), ("Recall", False)])
def test_tlc_checks_the_objects_a_written_list_names(tmp_path, kind, taken):
    from pathlib import Path

    from toprope.tla.tlc import model_check
    d = never_pulled(("S-1",))
    d.operations["pull_from_shelves"].steps[1].for_each = f"['S-1', '{'S-2' if kind == 'Store' else 'R-2'}']"
    r = model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")
    assert r["verdict"] == "violation" and r["replay"]["reproduced"] if taken else r["judged"].startswith("checked in part")


@pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
def test_a_written_list_with_an_empty_link_is_refused_by_tlc_too(tmp_path):
    from pathlib import Path

    from toprope.tla.tlc import model_check
    d = never_pulled(("S-1",))
    d.links["main"] = d.links["stores"].model_copy(update={"cardinality": "many-to-one"})
    d.operations["pull_from_shelves"].steps[1].for_each = "[target.main]"
    assert model_check(d, Path(os.environ["TOPROPE_TLC_JAR"]), tmp_path, "t")["judged"] == "checked"
