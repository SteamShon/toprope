"""Decision records (ADR-0072 §1).

Before, a rule commit recorded its proposal, checks, approval and evidence, but not the question it
answered or the facts it used and as of when; a decision on a fact or a binding was recorded nowhere
Toprope could read. Now one record holds them, in the commit store, under the rule that only a person
confirms.
"""
import json

import pytest
import yaml
from test_decl import schema_doc_domain

from toprope.commits import CommitError, CommitStore
from toprope.commits.cli import main as commits_cli

FACT = {"coordinate": "Experiment.traffic", "source": "analytics-warehouse", "as_of": "2026-12-05T09:00:00+00:00"}


@pytest.fixture
def store(tmp_path):
    (tmp_path / "d.domain.yaml").write_text(yaml.safe_dump(schema_doc_domain(), sort_keys=False))
    st = CommitStore(tmp_path / "commits")
    c, _ = st.commit(tmp_path / "d.domain.yaml", author="ana")
    return st, c.id


def decide(st, commit, **kw):
    args = dict(question="Can a lead approve experiments without a second reviewer?", facts=[FACT],
                changes=[{"kind": "commit", "ref": commit}], decided_by="ana", by="ana", by_kind="person",
                evidence=[{"kind": "discussion", "ref": "https://chat.example/thread/42"}])
    args.update(kw)
    return st.decide("example", **args)


def test_a_rule_commit_records_its_question_and_the_facts_it_used(store):
    st, c = store
    d = decide(st, c)
    assert (d["id"], d["status"], d["recorded"]) == ("d1", "confirmed", "when-made")
    [got] = st.decisions("example", c)
    assert got["question"].startswith("Can a lead approve")
    assert got["facts"] == [FACT]
    assert got["evidence"] == [{"kind": "discussion", "ref": "https://chat.example/thread/42"}]


def test_a_decision_on_a_fact_or_a_binding_needs_no_commit(store):
    st, _ = store
    d = st.decide("ad-ops", question="Do we keep the old pacing field?", facts=[FACT],
                  changes=[{"kind": "fact", "ref": "map:field/pacing_v1"}, {"kind": "binding", "ref": "agency-a-ops@1"}],
                  decided_by="ana", by="ana", by_kind="person")
    assert [x["kind"] for x in d["changes"]] == ["fact", "binding"]
    assert [x["id"] for x in st.decisions("ad-ops")] == ["d1"]


def test_an_agents_record_is_proposed_until_a_person_confirms_it(store):
    st, c = store
    d = decide(st, c, by="bot", by_kind="agent")
    assert d["status"] == "proposed"
    with pytest.raises(CommitError) as e:
        st.confirm_decision("example", d["id"], "bot", "agent")
    assert "only a person confirms a decision" in str(e.value)
    got = st.confirm_decision("example", d["id"], "ana", "person")
    assert (got["status"], got["confirmed_by"]) == ("confirmed", "ana")
    lines = (st.root / "example" / "decisions.jsonl").read_text().splitlines()
    assert [json.loads(x)["type"] for x in lines] == ["decision", "confirm"]       # never rewritten


@pytest.mark.parametrize("kw, says", [
    ({"question": " "}, "needs its question"),
    ({"facts": [{"coordinate": "x", "source": "y"}]}, "lacks as_of"),
    ({"facts": [{**FACT, "as_of": "yesterday"}]}, "is not a time"),
    ({"changes": []}, "changed nothing"),
    ({"changes": [{"kind": "commit", "ref": "9-nope"}]}, "no commit 9-nope"),
    ({"changes": [{"kind": "meeting", "ref": "x"}]}, "give `kind`"),
    ({"evidence": [{"kind": "hunch", "ref": "x"}]}, "not a pointer of a known kind"),
    ({"by_kind": "system"}, "by a person or an agent"),
])
def test_a_record_missing_what_a_later_reader_needs_is_refused(store, kw, says):
    st, c = store
    with pytest.raises(CommitError) as e:
        decide(st, c, **kw)
    assert says in str(e.value) and "Fix:" in str(e.value)
    assert st.decisions("example") == []


def test_the_cli_lists_decisions(store, capsys):
    st, c = store
    decide(st, c)
    commits_cli(["--commits", str(st.root), "decisions", "example", c])
    assert [d["id"] for d in json.loads(capsys.readouterr().out)] == ["d1"]


def test_a_fact_coordinate_the_domain_does_not_name_is_warned(store):
    """The stage-3 PoC rerun: a decision cited `Campaign.applied_lag_minutes`, which its domain does
    not declare, and it was taken without a word. A coordinate in the organization's map (with a
    scheme, `map:`) is not the domain's to check."""
    st, c = store
    facts = [FACT,                                                        # Experiment.traffic: not declared
             {"coordinate": "Experiment.status", "source": "warehouse", "as_of": FACT["as_of"]},
             {"coordinate": "Budget.cap", "source": "warehouse", "as_of": FACT["as_of"]},
             {"coordinate": "map:team/growth", "source": "org-map", "as_of": FACT["as_of"]}]
    d = decide(st, c, facts=facts)
    assert [w.split(" ")[0] for w in d["warnings"]] == ["Experiment.traffic", "Budget.cap"]
    assert all("Fix:" in w for w in d["warnings"])
    assert st.decisions("example")[0]["warnings"] == d["warnings"]
    bare = st.decide("ad-ops", question="q", facts=[FACT], changes=[{"kind": "fact", "ref": "map:x"}],
                     decided_by="ana", by="ana", by_kind="person")
    assert bare["warnings"] == []                                         # no commits: nothing to check against


def test_a_fact_coordinate_out_of_form_is_refused(store):
    st, c = store
    with pytest.raises(CommitError) as e:
        decide(st, c, facts=[{**FACT, "coordinate": "the traffic last week"}])
    assert "is not a coordinate" in str(e.value) and "Fix:" in str(e.value)
    assert st.decisions("example") == []
