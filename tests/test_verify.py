"""`toprope-verify`: one versioned report of whether an ontology's rules can be broken (ADR-0064 §3)."""
import asyncio
import json
from pathlib import Path

import jsonschema
import pytest

from toprope.decl import Domain, load_domain, load_yaml
from toprope.verify import REPORT_VERSION, verify
from toprope.verify.cli import main

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"
SCHEMA = json.loads((ROOT / "schema/verify-report.v1.schema.json").read_text())
API = ROOT / "examples/import/orders.openapi.yaml"


def holding():
    r = load_yaml(TWO.read_text())
    r["invariants"][0]["check"] = "target.status != 'held' or count(referrers('seat')) > 0"
    return Domain.model_validate(r)


def test_a_break_is_reported_with_its_flow_and_the_report_matches_its_schema():
    r = verify(load_domain(TWO), levels=("model",))
    jsonschema.validate(r, SCHEMA)
    assert r["report_version"] == REPORT_VERSION == 1 and r["ok"] is False
    [f] = r["findings"]
    assert (f["check"], f["kind"]) == ("harness", "exploration") and "held-seat-is-booked" in json.dumps(f["detail"])
    assert r["stories"] and "the worker stops" in r["stories"][0]
    assert "exploration" not in r["left_out"]                 # it stopped because it found the break
    assert r["checks"]["mutants"]["survived"] == [] and r["checks"]["tlc"] is None


def test_rules_that_hold_say_how_far_they_were_explored():
    r = verify(holding(), levels=("model",))
    jsonschema.validate(r, SCHEMA)
    assert r["ok"] and r["findings"] == [] and r["checks"]["exploration"]["complete"] is True
    short = verify(holding(), levels=("model",), depth=1)
    assert short["checks"]["exploration"]["complete"] is False and "a longer flow was not tried" in short["left_out"]["exploration"]


def test_a_draft_is_verified_and_its_unconfirmed_elements_are_listed():
    r = load_yaml(TWO.read_text())
    r["actions"]["hold_seat"]["status"] = "proposed"
    rep = verify(Domain.model_validate(r), levels=("model",))
    assert "actions.hold_seat" in rep["proposed"]


def test_the_command_writes_the_report_and_fails_on_a_break(tmp_path, capsys):
    out = tmp_path / "r.json"
    with pytest.raises(SystemExit) as e:
        main([str(TWO), "--levels", "model", "--json", str(out)])
    assert e.value.code == 1 and json.loads(out.read_text())["ok"] is False
    with pytest.raises(SystemExit) as e:
        main([str(API), "--from", "openapi", "--domain", "shop", "--levels", "model", "--json", str(out)])
    rep = json.loads(out.read_text())
    jsonschema.validate(rep, SCHEMA)
    assert rep["ontology"]["source"]["kind"] == "openapi" and rep["proposed"]    # an imported draft, unconfirmed
    with pytest.raises(SystemExit, match="no ontology given"):
        main([])


def test_verify_is_an_mcp_tool_that_changes_nothing():
    from mcp import Client

    from toprope.adapters.mcp import build_server
    from toprope.exec import Execution
    from toprope.identity import Caller, StaticIdentity
    from toprope.semantics.types import Actor
    from toprope.store import MemoryEventStore
    ex = Execution(holding(), MemoryEventStore(), StaticIdentity({"t": Caller(Actor("ana", "person", ("customer",)))}))
    ex.seed_world()
    before = ex.state("S-1")

    async def go():
        async with Client(build_server(ex, lambda: "t")) as c:
            ok = await c.call_tool("verify", {"declaration": TWO.read_text(), "depth": 5})
            bad = await c.call_tool("verify", {"declaration": "domain: [", "depth": 5})
            return ok.structured_content, bad
    rep, bad = asyncio.run(go())
    rep = rep.get("result", rep)
    jsonschema.validate(rep, SCHEMA)
    assert rep["ok"] is False and rep["ontology"]["source"] == {"kind": "mcp"}
    assert bad.is_error and "not a valid declaration" in bad.content[0].text
    assert ex.state("S-1") == before
