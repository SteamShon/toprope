"""Approvals (ADR-0015, ADR-0066 §2): a call that does not complete them is recorded and answered
`pending`; the one that completes them applies the action. One person approves once, an agent's
approval is its principal's, and any change to the object resets them."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from toprope.decl import Domain, validate_domain
from toprope.semantics.model import ReferenceModel
from toprope.types import Actor, Command, Grant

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


def test_the_tla_export_leaves_an_action_with_approvals_out_and_signals_it(tmp_path, monkeypatch):
    from toprope import gaps
    from toprope.tla import export
    log = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(log))
    e = export(Domain.model_validate(recall_domain()))
    assert "approvals" in e.left_out["start_recall"] and "edit_note" not in e.left_out
    assert ("left-out", "tla:approvals") in {(r["kind"], r["coord"]) for r in map(json.loads, log.read_text().splitlines())}


def test_the_joint_explorer_takes_each_approval_as_a_move():
    from toprope.harness import Harness
    raw = recall_domain()
    raw["invariants"] = [{"id": "never-started", "on": "Recall", "scope": "cross", "check": "target.state == 'draft'",
                          "reason": "Stands for any rule the started recall breaks."}]
    r = Harness(Domain.model_validate(raw), levels=("model",)).run(explore_examples=50, races=False, mechanical=0)
    found = [f for f in r.findings if f.kind == "exploration"]
    assert found and [(s["action"], s["outcome"]) for s in found[0].detail["steps"]] == [
        ("start_recall", "pending"), ("start_recall", "ok")]
