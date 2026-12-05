"""A decision left in a chat thread or a pull request, captured after the fact (ADR-0072 §2).

Before, `recorded: after` was a label only: a record could say it was captured later without
pointing at where it was left, and a person had no list of drafts waiting for them.
"""
import json

import pytest
from test_decisions import FACT, decide, store  # noqa: F401  (the fixture)

from toprope.commits import CommitError
from toprope.commits.cli import main as commits_cli

PR = {"kind": "discussion", "ref": "https://github.com/acme/ads/pull/88"}


def test_a_record_captured_after_the_fact_points_at_where_it_was_left(store):
    st, c = store
    for evidence in ([], [{"kind": "source", "ref": "docs:a.md#L1"}]):
        with pytest.raises(CommitError) as e:
            decide(st, c, recorded="after", evidence=evidence, by="bot", by_kind="agent")
        assert "captured after the fact" in str(e.value) and "discussion" in str(e.value) and "Fix:" in str(e.value)
    d = decide(st, c, recorded="after", evidence=[PR], by="bot", by_kind="agent")
    assert (d["recorded"], d["status"]) == ("after", "proposed")


@pytest.mark.parametrize("ref", ["the thread on Tuesday", "#ads-ops", "github.com/acme/ads/pull/88"])
def test_a_discussion_is_a_link(store, ref):
    st, c = store
    with pytest.raises(CommitError) as e:
        decide(st, c, evidence=[{"kind": "discussion", "ref": ref}])
    assert "is not a link" in str(e.value) and "Fix:" in str(e.value)


def test_a_person_lists_the_drafts_waiting_for_them(store, capsys):
    st, c = store
    decide(st, c)                                                            # d1: a person's, confirmed
    decide(st, c, recorded="after", evidence=[PR], by="bot", by_kind="agent")   # d2: drafted, proposed
    commits_cli(["--commits", str(st.root), "decisions", "example", "--proposed"])
    rows = json.loads(capsys.readouterr().out)
    assert [(r["id"], r["recorded"], r["evidence"][0]["ref"]) for r in rows] == [("d2", "after", PR["ref"])]
    st.confirm_decision("example", "d2", "ana", "person")
    commits_cli(["--commits", str(st.root), "decisions", "example", "--proposed"])
    assert json.loads(capsys.readouterr().out) == []
