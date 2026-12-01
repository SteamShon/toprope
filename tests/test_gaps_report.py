"""Which layer fixes a gap, and what a declaration adds to its domain (ADR-0063 §2, §3, §6)."""
import copy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from toprope import gaps
from toprope.decl import Domain, load_yaml
from toprope.gaps.cli import main
from toprope.gaps.report import compare, extends_domain, lines, report

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"


@pytest.fixture
def log(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    return f


def internal(base: dict) -> dict:
    """A company's declaration on the two-stores domain: one property, one state, one action and
    one invariant added to the domain's Seat, and an object of its own."""
    r = copy.deepcopy(base)
    r["domain"] = "acme-seats"
    r["builds_on"] = {"domain": base["domain"], "version": base["version"], "from": "base.domain.yaml"}
    r["objects"]["Seat"]["properties"]["vip_code"] = {"type": "string", "optional": True}
    field = r["transitions"]["Seat"]["field"]
    r["objects"]["Seat"]["properties"][field]["enum"].append("blocked")
    r["transitions"]["Seat"]["matrix"]["blocked"] = {a: "n/a" for a in r["transitions"]["Seat"]["matrix"]["free"]}
    r["actions"]["acme_block"] = {"description": "Block a seat.", "actor": ["system"], "target": "Seat"}
    for row in r["transitions"]["Seat"]["matrix"].values():
        row["acme_block"] = "n/a"
    r["invariants"].append({"id": "acme-vip", "on": "Seat", "scope": "aggregate", "check": "true", "reason": "VIP seats stay."})
    r["objects"]["AcmeNote"] = {"properties": {"text": {"type": "string"}}}
    return r


def test_builds_on_takes_the_short_form_or_the_file():
    r = load_yaml(TWO.read_text())
    assert Domain.model_validate({**r, "builds_on": "ads@3"}).builds_on.version == 3
    b = Domain.model_validate({**r, "builds_on": {"domain": "ads", "version": 3, "from": "x.yaml"}}).builds_on
    assert (b.domain, b.from_) == ("ads", "x.yaml")
    with pytest.raises(ValidationError, match="<domain>@<version>"):
        Domain.model_validate({**r, "builds_on": "ads"})


def test_what_a_declaration_adds_to_its_domains_objects_is_named_by_the_domains_element_only():
    base = load_yaml(TWO.read_text())
    found = extends_domain(Domain.model_validate(internal(base)), Domain.model_validate(base))
    head = f"domain:{base['domain']}:objects.Seat"
    assert sorted(found) == sorted([(f"{head}.properties", "objects.Seat.properties.vip_code"),
                                    (f"{head}.states", "transitions.Seat.blocked"),
                                    (f"{head}.actions", "actions.acme_block"),
                                    (f"{head}.invariants", "invariants.acme-vip")])
    assert not any("acme" in c or "vip" in c or "AcmeNote" in c for c, _ in found)   # the company's names stay in `where`


def test_compare_records_each_addition_once_and_says_what_it_compared(log, tmp_path):
    base = load_yaml(TWO.read_text())
    (tmp_path / "base.domain.yaml").write_text(yaml.safe_dump(base))
    mine = tmp_path / "acme.domain.yaml"
    mine.write_text(yaml.safe_dump(internal(base)))
    assert compare(mine)["additions"] == 4
    gaps._forget()
    compare(mine)                                                   # a second run adds nothing
    assert len(gaps.read(log)) == 4 and {e["kind"] for e in gaps.read(log)} == {"extends-domain"}
    newer = {**base, "version": base["version"] + 1}
    (tmp_path / "base.domain.yaml").write_text(yaml.safe_dump(newer))
    assert "pins" in compare(mine)["newer"]
    r = internal(base)
    r["builds_on"] = f"{base['domain']}@{base['version']}"
    mine.write_text(yaml.safe_dump(r))
    assert "add `from:" in compare(mine)["problem"]


def test_the_report_names_the_layer_what_to_do_meanwhile_and_what_a_release_closed():
    sig = [{"kind": "gap-error", "coord": "error:proxy-shared-store-lock", "version": "0.1.0", "at": "a"},
           {"kind": "gap-error", "coord": "error:proxy-shared-store-lock", "version": "0.1.0", "at": "b"},
           {"kind": "left-out", "coord": "tla:non-integer-number", "version": "0.1.0", "at": "a"},
           {"kind": "extends-domain", "coord": "domain:ads:objects.Campaign.properties", "version": "0.1.0",
            "at": "a", "where": "acme.domain.yaml:objects.Campaign.properties.x"}]
    rows = report(sig, closed={"0.2.0": ["tla:non-integer-number"], "0.0.9": ["error:proxy-shared-store-lock"]})
    by = {r["coord"]: r for r in rows}
    assert by["error:proxy-shared-store-lock"]["runs"] == 2 and by["error:proxy-shared-store-lock"]["layer"] == "framework"
    assert "--store sqlite:FILE" in by["error:proxy-shared-store-lock"]["meanwhile"]       # the error's own fix
    assert by["error:proxy-shared-store-lock"]["closed_in"] is None                        # closed before it was seen
    assert by["tla:non-integer-number"]["closed_in"] == "0.2.0" and rows[-1]["coord"] == "tla:non-integer-number"
    assert by["domain:ads:objects.Campaign.properties"]["layer"] == "domain"
    text = "\n".join(lines(rows))
    assert "[domain] extends-domain: adds to the domain's objects.Campaign.properties, 1 place(s)" in text
    assert "Closed in 0.2.0" in text and "remove your workaround" in text


def test_the_command_reports_and_refuses_where_there_is_no_log(log, tmp_path, monkeypatch, capsys):
    gaps.record("not-built", "schema:actions.approvals")
    main([])
    assert "[framework] not-built: schema:actions.approvals, 1 run(s). Meanwhile: leave the construct out" in capsys.readouterr().out
    monkeypatch.setenv(gaps.ENV, "off")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="no gap log here"):
        main([])
