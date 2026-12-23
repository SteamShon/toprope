"""What leaves a repository: a coordinate, or an anonymous shape, written by a person (ADR-0063 §4)."""
import re

import pytest
import yaml

from toprope import gaps
from toprope.decl import load_yaml
from toprope.gaps.cli import main
from toprope.gaps.export import proposal, shape
from toprope.gaps.report import report

from pathlib import Path

TOKENS = Path(__file__).resolve().parent.parent / "examples/proxy/tokens.yaml"

# A company's declaration, written to carry every kind of name, string and number it might hold.
ACME = load_yaml("""
domain: acme-billing
version: 7
roles: [acme_finance_lead]
objects:
  AcmeInvoice:
    description: Invoices from the Gangnam office.
    properties:
      stage: {enum: [drafted, awaiting_finance_signoff, settled]}
      vip_discount_rate: {type: number}
      kakao_pay_ref: {type: string}
      region: {type: string}
actions:
  approve_acme_rebate:
    description: Approve a rebate for a VIP client.
    actor: [acme_finance_lead]
    target: AcmeInvoice
    approvals: {by: [acme_finance_lead]}
    params:
      rebate_amount: {type: number}
    preconditions:
      - id: under-the-cap
        check: "params.rebate_amount <= target.vip_discount_rate * 37 and target.region == 'seoul-gangnam'"
        reason: Rebates over 37% need the CFO, per the 2026 Acme policy.
    effects:
      - call: mcp:acme_ledger_post
        with: {ledger_account: target.kakao_pay_ref, amount: params.rebate_amount}
        reply: record_post
transitions:
  AcmeInvoice:
    field: stage
    matrix:
      drafted: {approve_acme_rebate: awaiting_finance_signoff}
      awaiting_finance_signoff: {approve_acme_rebate: {deny: Already waiting on Ji-woo in finance.}}
      settled: {approve_acme_rebate: n/a}
invariants:
  - id: acme-cap
    on: AcmeInvoice
    scope: aggregate
    check: "target.vip_discount_rate < 12.5"
    reason: Acme never discounts past 12.5 percent.
world:
  fixtures:
    - AcmeInvoice: {id: ACME-INV-0042, stage: drafted, vip_discount_rate: 3, kakao_pay_ref: KP-9, region: busan}
""")
SECRETS = ["acme", "gangnam", "seoul", "busan", "vip", "kakao", "rebate", "ledger", "finance", "signoff",
           "drafted", "settled", "region", "record_post", "cfo", "ji-woo", "policy", "invoice", "kp-9", "cap"]


def leaks(obj) -> list[str]:
    text = yaml.safe_dump(obj, allow_unicode=True).lower()
    # placeholders carry digits (p1, s2); a number of the company's would stand alone
    return [s for s in SECRETS if s in text] + (["a number"] if re.search(r"(?<![a-z])\d", text) else [])


@pytest.mark.parametrize("kind, coord, places", [
    ("not-built", "schema:actions.approvals", []),
    ("left-out", "tla:non-integer-number", ["invariant acme-cap"]),
    ("left-out", "tla:function:count", ["approve_acme_rebate"]),
    ("extends-domain", "domain:billing:objects.AcmeInvoice.properties",
     ["acme.domain.yaml:objects.AcmeInvoice.properties.kakao_pay_ref"]),
])
def test_a_shape_holds_no_name_string_or_number_of_the_company(kind, coord, places):
    s = shape(ACME, kind, coord, places)
    assert s and leaks(s) == [], leaks(s)
    assert "world" not in s and "fixtures" not in yaml.safe_dump(s)


def test_a_shape_keeps_the_structure_and_the_languages_words():
    s = shape(ACME, "not-built", "schema:actions.approvals", [])
    [(a, act)] = s["actions"].items()
    assert a == "a1" and act["actor"] == ["r1"] and act["target"] == "Object A" and act["description"] == "…"
    pre = act["preconditions"][0]
    assert pre["reason"] == "…" and pre["check"] == "params.x1 <= target.p1 * N and target.p2 == '…'"
    assert re.fullmatch(r"mcp:x\d+", act["effects"][0]["call"]) and set(act["effects"][0]["with"].values()) == {"target.p3", "params.x1"}
    assert act["approvals"] == {"by": ["r1"]}      # `by` is the language's word (approvals, observed)
    [(o, ob)] = s["objects"].items()
    tr = s["transitions"][o]
    assert o == "Object A" and ob["properties"][tr["field"]] == {"enum": ["s1", "s2", "s3"]}
    assert tr["matrix"] == {"s1": {"a1": "s2"}, "s2": {"a1": {"deny": "…"}}, "s3": {"a1": "n/a"}}


def test_the_default_is_the_coordinate_only():
    rows = report([{"kind": "left-out", "coord": "tla:non-integer-number", "version": "0.1.0", "at": "t",
                    "where": "invariant acme-cap"}])
    p = proposal("left-out", "tla:non-integer-number", rows)
    assert set(p) == {"toprope-gap-proposal", "kind", "coord", "layer", "framework", "seen_in", "runs", "places"}
    assert "acme" not in yaml.safe_dump(p)
    with pytest.raises(ValueError, match="no left-out gap"):
        proposal("left-out", "tla:other", rows)


@pytest.fixture
def logged(tmp_path, monkeypatch):
    f = tmp_path / "gaps.jsonl"
    monkeypatch.setenv(gaps.ENV, str(f))
    gaps._forget()
    gaps.record("left-out", "tla:non-integer-number", "invariant acme-cap")
    (tmp_path / "acme.domain.yaml").write_text(yaml.safe_dump(ACME))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(monkeypatch, token, tty, answer, *extra):
    import sys
    monkeypatch.setenv("TOPROPE_TOKEN", token)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: answer)
    main(["export", "left-out", "tla:non-integer-number", "--identity", f"static:{TOKENS}", *extra])


def test_only_a_person_at_a_terminal_writes_it(logged, monkeypatch, capsys):
    with pytest.raises(SystemExit, match="is an agent"):
        run(monkeypatch, "t-sam", True, "y")
    with pytest.raises(SystemExit, match="requires a person at a terminal"):
        run(monkeypatch, "t-dana", False, "y")
    with pytest.raises(SystemExit, match="not written"):
        run(monkeypatch, "t-dana", True, "n")
    assert not list(logged.glob("gap-*.yaml"))
    run(monkeypatch, "t-dana", True, "y", "--shape", "--from", "acme.domain.yaml")
    [f] = logged.glob("gap-*.yaml")
    p = yaml.safe_load(f.read_text())
    assert p["coord"] == "tla:non-integer-number" and p["shape"]["invariants"][0]["check"] == "target.p1 < N"
    assert leaks({k: v for k, v in p.items() if k not in ("framework", "seen_in", "runs", "places",
                                                         "toprope-gap-proposal")}) == []
    assert "Toprope sends nothing" in capsys.readouterr().out
