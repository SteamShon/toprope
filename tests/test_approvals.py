"""Approvals (ADR-0015, ADR-0066 §2): a call that does not complete them is recorded and answered
`pending`; the one that completes them applies the action. One person approves once, an agent's
approval is its principal's, and any change to the object resets them."""
import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from toprope.decl import Domain, validate_domain
from toprope.semantics.model import ReferenceModel
from toprope.types import Actor, Command, Grant

tlc = pytest.mark.skipif(not os.environ.get("TOPROPE_TLC_JAR"), reason="TLC runs where TOPROPE_TLC_JAR names its jar")
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
QA, QB = Actor("qa-ana", "person", ("quality",)), Actor("qa-ben", "person", ("quality",))
LEGAL = Actor("legal-lee", "person", ("legal",))
BOTH = Actor("pat", "person", ("quality", "legal"))
CLERK = Actor("clerk-cy", "person", ("clerk",))


def recall_domain(**approvals) -> dict:
    """A product recall: quality and legal each sign off before it starts."""
    return {
        "domain": "recalls", "version": 1,
        "purpose": {"problem": "A recall starts only once quality and legal have both signed off."},
        "roles": ["quality", "legal", "clerk"],
        "objects": {"Recall": {"properties": {
            "state": {"enum": ["draft", "active"]}, "note": {"type": "string", "optional": True},
            "reason": {"type": "string", "optional": True}}}},
        "actions": {
            "start_recall": {"description": "Start the recall.", "actor": ["quality", "legal"], "target": "Recall",
                             "params": {"reason": {"type": "string"}},
                             "effects": [{"set": {"target.reason": "params.reason"}}],
                             "approvals": approvals or {"from_each": ["quality", "legal"]}},
            "edit_note": {"description": "Edit the note.", "actor": ["clerk"], "target": "Recall",
                          "params": {"note": {"type": "string"}}, "effects": [{"set": {"target.note": "params.note"}}]},
        },
        "transitions": {"Recall": {"field": "state", "initial": "draft", "matrix": {
            "draft": {"start_recall": "active", "edit_note": "draft"},
            "active": {"start_recall": {"deny": "Already started."}, "edit_note": "active"}}}},
        "world": {"fixtures": [{"Recall": {"id": "R-1", "state": "draft"}}]},
    }


def model(**approvals) -> ReferenceModel:
    return ReferenceModel(Domain.model_validate(recall_domain(**approvals)), clock=lambda: T0)


def start(m: ReferenceModel, who: Actor, at: datetime = T0, reason: str = "lot 7 contaminated", **kw):
    return m.execute(Command(who, "start_recall", "R-1", {"reason": reason}, at=at, **kw))


def test_each_approval_but_the_last_is_pending_and_changes_nothing():
    m = model()
    o = start(m, QA)
    assert (o.status, o.code) == ("pending", "approvals") and "one person with role legal" in o.reason
    assert m.lookup("R-1")[1]["state"] == "draft"
    assert [e.type for e in m.store.read("R-1")][-1] == "ApprovalRecorded"
    o = start(m, LEGAL)
    assert o.ok and o.state["state"] == "active" and o.state["reason"] == "lot 7 contaminated"
    applied = m.store.read("R-1")[-1]
    assert applied.kind == "domain" and [a["person"] for a in applied.payload["approved_by"]] == ["qa-ana", "legal-lee"]


def test_one_person_approves_once_and_cannot_cover_two_roles():
    m = model()
    assert start(m, BOTH).status == "pending"
    o = start(m, BOTH)
    assert (o.status, o.code) == ("denied", "approvals") and "approves once" in o.reason
    assert start(m, LEGAL).ok                   # legal is still needed: pat counted for quality only


def test_a_role_already_counted_does_not_count_again():
    m = model()
    assert start(m, QA).status == "pending"
    o = start(m, QB)
    assert (o.status, o.code) == ("denied", "approvals") and "would not count" in o.reason


def test_count_from_a_role_needs_that_many_people():
    m = model(count=2, from_role="quality")
    assert start(m, QA).status == "pending"
    assert start(m, LEGAL).code == "approvals"          # holds the actor rule, not from_role
    assert start(m, QB).ok


def test_a_change_to_the_object_resets_the_approvals():
    m = model()
    assert start(m, QA).status == "pending"
    assert m.execute(Command(CLERK, "edit_note", "R-1", {"note": "call the stores"}, at=T0)).ok
    o = start(m, LEGAL)
    assert o.status == "pending" and "one person with role quality" in o.reason


def test_an_approval_older_than_within_no_longer_counts():
    m = model(from_each=["quality", "legal"], within={"hours": 48})
    assert start(m, QA).status == "pending"
    assert start(m, LEGAL, at=T0 + timedelta(hours=49)).status == "pending"
    assert start(m, QA, at=T0 + timedelta(hours=50)).ok          # the old one expired; this one counts


def test_an_approval_counts_only_for_the_same_params():
    m = model()
    assert start(m, QA).status == "pending"
    assert start(m, LEGAL, reason="another reason").status == "pending"


def test_an_agents_approval_is_its_principals():
    m = model()
    agent = Actor("qa-ana-assistant", "agent", ("quality",))
    grant = Grant("g-1", frozenset({"start_recall"}))
    assert start(m, agent, on_behalf_of=QA, grant=grant).status == "pending"
    o = start(m, QA)
    assert (o.status, o.code) == ("denied", "approvals") and "qa-ana already approved" in o.reason


def test_the_shape_of_approvals_is_checked():
    with pytest.raises(ValidationError, match="`count` and `from_role` together"):
        Domain.model_validate(recall_domain(count=2))
    with pytest.raises(ValidationError, match="distinct: false"):
        Domain.model_validate(recall_domain(count=2, from_role="quality", distinct=False))
    d = Domain.model_validate(recall_domain(from_each=["quality", "clerk"]))
    assert ("unknown-role", "actions.start_recall.approvals") in {(i.code, i.where) for i in validate_domain(d)}


@pytest.mark.parametrize("approvals", [{"from_each": ["quality", "legal"]},
                                       {"count": 2, "from_role": "quality"},
                                       {"count": 2, "from_role": "quality", "from_each": ["quality", "legal"]}],
                         ids=["from_each", "count", "both"])
def test_the_harness_catches_every_mutant_of_an_action_with_approvals(approvals):
    from toprope.harness import Harness
    from toprope.harness.mutants import run_mutants
    d = Domain.model_validate(recall_domain(**approvals))
    r = Harness(d, levels=("model", "execution")).run(explore_examples=0, races=False, mechanical=0)
    assert r.ok, r.findings                         # the declaration as built passes
    planned = {c.id.split(":")[0] for c in Harness(d).planner.cases()}
    assert {"approve", "approve-twice", "approve-reset"} <= planned
    out = run_mutants(d)
    ids = [m["mutant"] for m in out["survived"]]
    assert out["total"] > 0 and ids == []


def test_the_tla_export_counts_approvals_and_has_as_many_people_as_they_need():
    from toprope.tla import export
    e = export(Domain.model_validate(recall_domain(count=3, from_role="quality")))
    assert e.left_out == {} and "appr" in e.module
    assert [a for r, a in e.actors.items() if r.startswith("quality")] == ["quality-1", "quality-2", "quality-3"]


def test_the_world_names_the_people_who_approve():
    from toprope.tla import export
    raw = recall_domain(count=2, from_role="quality")
    raw["world"]["actors"] = {"quality": ["qa-ana", "qa-ben"]}
    assert {"qa-ana", "qa-ben"} <= set(export(Domain.model_validate(raw)).actors.values())


BOTH_KINDS = {"count": 2, "from_role": "quality", "from_each": ["legal", "quality"]}


@tlc
@pytest.mark.parametrize("scope", ["aggregate", "cross"])
@pytest.mark.parametrize("approvals, calls", [({"from_each": ["quality", "legal"]}, 2), ({"count": 2, "from_role": "quality"}, 2),
                                              (BOTH_KINDS, 3)])
def test_tlc_takes_the_step_once_everyone_approved(tmp_path, approvals, calls, scope):
    raw = recall_domain(**approvals)
    raw["invariants"] = [{"id": "never", "on": "Recall", "scope": scope, "check": "target.state == 'draft'", "reason": "No."}]
    r = checked(raw, tmp_path)
    assert r["judged"] == "violation: known", r["judged"]
    if scope == "cross":                    # no guard stops it before the last one approves
        assert [s["status"] for s in r["replay"]["steps"]] == ["pending"] * (calls - 1) + ["ok"]


@tlc
def test_tlc_needs_every_approval_for_the_same_call_with_nothing_in_between(tmp_path):
    """Ending needs legal, who may only approve a noted recall; the note, made in between, drops what was approved."""
    raw = recall_domain()
    raw["actions"]["start_recall"]["actor"] = [{"role": "quality", "where": "target.note == null"},
                                               {"role": "legal", "where": "target.note != null"}]
    raw["invariants"] = [{"id": "never", "on": "Recall", "scope": "cross", "check": "target.state == 'draft'", "reason": "No."}]
    assert checked(raw, tmp_path)["judged"].startswith("checked, but never took start_recall:")


@tlc
@pytest.mark.parametrize("reserved, verdict", [(True, "checked"), (False, "violation: known")])
def test_a_reservation_is_asked_when_the_last_one_approves(tmp_path, reserved, verdict):
    raw = recall_domain()
    raw["objects"]["Lot"] = {"properties": {"name": {"type": "string"}}}
    raw["links"] = {"lot": {"from": "Recall", "to": "Lot", "cardinality": "many-to-one"}}
    raw["world"]["fixtures"] = [{"Lot": {"id": "L-1", "name": "a"}},
                                *({"Recall": {"id": f"R-{k}", "state": "draft", "lot": "L-1"}} for k in (1, 2))]
    raw["invariants"] = [{"id": "one", "on": "Lot", "scope": "cross", "reason": "One at a time.",
                          "check": "count(referrers('lot'), r, r.state == 'active') <= 1"}]
    if reserved:
        raw["reservations"] = {"lot": {"on": "Recall", "key": "target.lot", "while_in": ["active"], "capacity": 1}}
    assert checked(raw, tmp_path)["judged"] == verdict


def not_the_author(scope: str = "cross") -> dict:
    """Two of quality end it, and neither is who proposed it. With two people in the model, nobody could."""
    raw = recall_domain(count=2, from_role="quality")
    raw["objects"]["Recall"]["properties"]["author"] = {"type": "string"}
    raw["actions"]["start_recall"].update(actor=["quality"], preconditions=[
        {"id": "not-own", "check": "target.author != null and actor.id != target.author", "reason": "The author does not approve."}])
    raw["actions"]["edit_note"].update(actor=["quality"], params={}, effects=[{"set": {"target.author": "actor.id"}}])
    raw["invariants"] = [{"id": "never", "on": "Recall", "scope": scope, "check": "target.state == 'draft'", "reason": "No."}]
    return raw


@tlc
@pytest.mark.parametrize("scope", ["aggregate", "cross"])
@pytest.mark.parametrize("names", [None, ["ana", "ben", "cy"]])
def test_there_are_people_left_where_the_author_may_not_approve(tmp_path, scope, names):
    raw = not_the_author(scope)
    raw["world"]["actors"] = {"quality": names} if names else {}
    assert checked(raw, tmp_path)["judged"] == "violation: known"


@tlc
def test_one_person_named_for_two_roles_does_not_hide_the_step(tmp_path):
    raw = recall_domain()
    raw["world"]["actors"] = {"quality": ["ana"], "legal": ["ana"]}
    raw["invariants"] = [{"id": "never", "on": "Recall", "scope": "cross", "check": "target.state == 'draft'", "reason": "No."}]
    assert checked(raw, tmp_path)["judged"] == "violation: known"


@tlc
def test_a_role_named_like_one_more_person_of_another(tmp_path):
    raw = recall_domain(count=2, from_role="quality")
    raw["roles"].append("quality_2")
    raw["actions"]["edit_note"]["actor"] = ["quality_2"]
    raw["invariants"] = [{"id": "any", "on": "Recall", "scope": "cross", "check": "target.state != ''", "reason": "x"}]
    assert checked(raw, tmp_path)["judged"] == "checked"


@tlc
def test_an_approval_stands_when_its_person_could_no_longer_give_it(tmp_path):
    """Quality approves, then takes over the lot's inspection, which bars them from approving: the gate counts it."""
    from toprope.harness import run_harness
    raw = recall_domain()
    raw["objects"]["Lot"] = {"properties": {"inspector": {"type": "string"}}}
    raw["links"] = {"lot": {"from": "Recall", "to": "Lot", "cardinality": "many-to-one"}}
    raw["world"]["fixtures"] = [{"Lot": {"id": "L-1", "inspector": "clerk-1"}}, {"Recall": {"id": "R-1", "state": "draft", "lot": "L-1"}}]
    raw["actions"]["inspect"] = {"description": "Inspect.", "actor": ["quality"], "target": "Lot",
                                 "preconditions": [{"id": "early", "reason": "Too late.",
                                                    "check": "count(referrers('lot'), r, r.state == 'active') == 0"}],
                                 "effects": [{"set": {"target.inspector": "actor.id"}}]}
    raw["actions"]["start_recall"]["preconditions"] = [{"id": "apart", "check": "actor.id != target.lot.inspector", "reason": "Not them."}]
    raw["invariants"] = [{"id": "apart", "on": "Recall", "scope": "cross", "reason": "No.",
                          "check": "target.state != 'active' or target.lot.inspector != 'quality-1'"}]
    assert checked(raw, tmp_path)["judged"] == "violation: known"
    assert not run_harness(Domain.model_validate(raw), levels=("model",), races=False).ok


@tlc
@pytest.mark.parametrize("first", ["aggregate", "cross"])
def test_an_approval_that_another_invariants_guard_stops_is_a_known_break(tmp_path, first):
    raw = recall_domain()
    raw["objects"]["Recall"]["properties"]["by"] = {"type": "string"}
    raw["actions"]["start_recall"]["effects"] = [{"set": {"target.by": "actor.id"}}]
    raw["invariants"] = [{"id": "a", "on": "Recall", "scope": first, "check": "target.by != 'quality-1'", "reason": "Not quality."},
                         {"id": "b", "on": "Recall", "scope": "aggregate", "check": "target.by != 'legal-1'", "reason": "Not legal."}]
    assert checked(raw, tmp_path)["judged"] == "violation: known"


def test_more_people_take_only_what_reads_who_acts():
    """Every one of them trying every action spent the wider search's commands on moves it had made."""
    from toprope.harness import Harness
    from toprope.harness.wider import Wider
    takes = Wider(Harness(Domain.model_validate(recall_domain(count=3, from_role="quality")), levels=("model",))).takes
    assert len(takes["start_recall"]) == len(takes["edit_note"]) + 2


def checked(raw: dict, out) -> dict:
    from pathlib import Path

    from toprope.tla.tlc import model_check
    return model_check(Domain.model_validate(raw), Path(os.environ["TOPROPE_TLC_JAR"]), out, "t")


def test_an_action_that_leaves_the_object_as_it_was_resets_its_approvals():
    """As the gate does: the explorer kept them, and completed them with one call less."""
    from toprope.harness import Harness
    raw = recall_domain()
    raw["world"]["fixtures"][0]["Recall"]["note"] = "example"
    raw["actions"]["edit_note"]["effects"] = []
    raw["invariants"] = [{"id": "any", "on": "Recall", "scope": "cross", "check": "target.state != ''", "reason": "x"}]
    from toprope.harness.joint import Joint, State, _freeze
    j = Joint(Harness(Domain.model_validate(raw), levels=("model",)))
    start_ = State(_freeze({"R-1": ("Recall", dict(raw["world"]["fixtures"][0]["Recall"]))}), ())
    waiting = next(n for m, n in j.moves(start_) if m["outcome"] == "pending")
    assert waiting.approved
    assert [n.approved for m, n in j.moves(waiting) if m["action"] == "edit_note"] == [()]


def test_the_joint_explorer_takes_each_approval_as_a_move():
    from toprope.harness import Harness
    raw = recall_domain()
    raw["invariants"] = [{"id": "never-started", "on": "Recall", "scope": "cross", "check": "target.state == 'draft'",
                          "reason": "Stands for any rule the started recall breaks."}]
    r = Harness(Domain.model_validate(raw), levels=("model",)).run(explore_examples=50, races=False, mechanical=0)
    found = [f for f in r.findings if f.kind == "exploration"]
    assert found and [(s["action"], s["outcome"]) for s in found[0].detail["steps"]] == [
        ("start_recall", "pending"), ("start_recall", "ok")]
