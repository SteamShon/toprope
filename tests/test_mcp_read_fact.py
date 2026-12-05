"""A read through MCP that the base cannot answer names the source it lacked (ADR-0072 §3).

Before, `missing-source` was written only when someone ran `toprope-gaps missing`; an agent asking
the gate for a fact it did not hold got `get_object`'s state, with nothing to say the fact was
missing or where it would come from. Now `read_fact` answers with the value and where it was read
from, or says the base does not hold it and writes the signal itself.
"""
import pytest
import yaml
from test_bindings import DOMAIN
from test_mcp_server import As, make_ex, payload, run

from mcp import Client
from toprope import gaps
from toprope.adapters.mcp import build_server


@pytest.fixture
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def read(args):
    async def go():
        creds = As()
        creds.token = "t-ana"
        async with Client(build_server(make_ex(domain=yaml.safe_load(DOMAIN)), creds)) as c:
            return await c.call_tool("read_fact", args)
    return run(go())


def test_a_fact_the_object_holds_is_answered(log):
    out = payload(read({"object_id": "O-1", "property": "status"}))
    assert out["answered"] is True and out["value"] == "paid" and out["coordinate"] == "Order.status"
    assert gaps.read(log) == []


def test_an_observed_fact_never_recorded_names_the_action_that_records_it_not_a_missing_source(log):
    out = payload(read({"object_id": "O-1", "property": "days_since_purchase"}))
    assert out["answered"] is False and "read_age" in out["reason"] and "Fix:" in out["reason"]
    assert out["missing_source"] is None and gaps.read(log) == []


def test_a_fact_no_source_holds_writes_missing_source(log):
    out = payload(read({"object_id": "O-1", "property": "refund_reason", "source_kind": "chat",
                        "question": "Why did the customer ask for a refund?"}))
    assert out["answered"] is False and out["missing_source"] == "Order.refund_reason"
    assert "no source" in out["reason"] and "Fix:" in out["reason"]
    [e] = gaps.read(log)
    assert (e["kind"], e["coord"], e["source_kind"], e["where"]) == ("missing-source", "Order.refund_reason", "chat", "O-1")
    assert e["question"] == "Why did the customer ask for a refund?"
    out = payload(read({"object_id": "O-1", "property": "refund_reason"}))       # the kind is not known yet
    assert out["missing_source"] == "Order.refund_reason" and gaps.read(log)[-1]["source_kind"] == "unknown"


def test_an_unknown_source_kind_is_refused(log):
    res = read({"object_id": "O-1", "property": "refund_reason", "source_kind": "rumour"})
    assert res.is_error and "unknown source kind" in res.content[0].text


def test_a_property_out_of_form_is_refused_and_writes_nothing(log):
    res = read({"object_id": "O-1", "property": "refund reason"})
    assert res.is_error and "is not a coordinate" in res.content[0].text
    assert gaps.read(log) == []
