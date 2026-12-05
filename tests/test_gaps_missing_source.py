"""A question the base cannot answer names the source it lacked (ADR-0072 §3).

Before, a question no source could answer left no trace: which sources to add was found by trial
and error. Now it writes a `missing-source` signal, the report counts them by coordinate and source
kind, and the question's words stay in the local log only.
"""
import json

import pytest

from toprope import gaps
from toprope.gaps.cli import main
from toprope.gaps.export import proposal
from toprope.gaps.report import lines, report


@pytest.fixture
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def test_a_missing_source_is_counted_by_coordinate_and_source_kind(log):
    gaps.missing_source("Campaign.daily_cap", "platform-api", question="What is campaign 7's cap today?")
    gaps.missing_source("Campaign.daily_cap", "platform-api", question="Did the cap change on Monday?")
    gaps.missing_source("Campaign.daily_cap", "chat", question="Who raised the cap?")
    [e, *_] = gaps.read(log)
    assert (e["kind"], e["coord"], e["source_kind"]) == ("missing-source", "Campaign.daily_cap", "platform-api")
    assert e["question"] == "What is campaign 7's cap today?" and e["at"]
    rows = [r for r in report(closed={}) if r["kind"] == "missing-source"]
    assert [(r["coord"], r["source_kind"], r["asked"], r["layer"]) for r in rows] == [
        ("Campaign.daily_cap", "platform-api", 2, "sources"), ("Campaign.daily_cap", "chat", 1, "sources")]
    assert rows[0]["questions"] == ["What is campaign 7's cap today?", "Did the cap change on Monday?"]
    text = "\n".join(lines(rows))
    assert "[sources] missing-source: Campaign.daily_cap from a platform-api source, asked 2 time(s)" in text


def test_a_source_kind_toprope_does_not_know_is_refused(log):
    with pytest.raises(ValueError) as e:
        gaps.missing_source("Campaign.daily_cap", "rumour")
    assert "Fix:" in str(e.value) and "platform-api" in str(e.value)


def test_the_questions_words_never_leave(log):
    gaps.missing_source("Campaign.daily_cap", "lineage", question="Which job writes the cap?")
    with pytest.raises(ValueError) as e:
        proposal("missing-source", "Campaign.daily_cap", report(closed={}))
    assert "stays in this repository" in str(e.value) and "Fix:" in str(e.value)


def test_toprope_gaps_missing_records_one(log, capsys):
    main(["missing", "Order.refund_reason", "--source-kind", "code", "--question", "Why was O-1 refunded?"])
    assert "recorded missing-source: Order.refund_reason from a code source" in capsys.readouterr().out
    main(["--json"])
    [row] = [r for r in json.loads(capsys.readouterr().out)["gaps"] if r["kind"] == "missing-source"]
    assert (row["kind"], row["coord"], row["source_kind"]) == ("missing-source", "Order.refund_reason", "code")


@pytest.mark.parametrize("coord", ["the daily cap", "Campaign.daily cap", "Campaign..cap", "Campaign.a.b",
                                   "Map:team/growth", "map:", ":x"])
def test_a_coordinate_has_one_form(log, coord):
    """The stage-3 PoC rerun: a coordinate was free text. Now it is `Object.property` or a name in the
    domain, or `<scheme>:<path>` in the organization's map."""
    with pytest.raises(ValueError) as e:
        gaps.missing_source(coord, "chat")
    assert "is not a coordinate" in str(e.value) and "Fix:" in str(e.value)
    assert gaps.read(log) == []
    for ok in ("Campaign.daily_cap", "record_applied", "map:team/growth", "lineage:jobs/meta-writer.py"):
        gaps.missing_source(ok, "chat")
