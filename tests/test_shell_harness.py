"""The `shell` harness level (ADR-0068 §4): each case goes through a person's form posts to
`toprope-shell`, and its outcome must be the model's."""
from pathlib import Path

import pytest

from toprope.decl import load_domain
from toprope.harness.run import run_harness
from toprope.shell import Shell

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = sorted(str(p.relative_to(ROOT)) for p in ROOT.glob("examples/**/*.domain.yaml")) + \
    sorted(str(p.relative_to(ROOT)) for p in ROOT.glob("domains/*/*.domain.yaml"))
RECALL = ROOT / "examples" / "recall" / "recall.domain.yaml"


def shell_findings(path) -> list:
    r = run_harness(load_domain(path), levels=("model", "shell"), explore_examples=0, races=False, mechanical=0)
    return [f for f in r.findings if f.level == "shell"]


@pytest.mark.parametrize("path", DOMAINS)
def test_the_shell_gives_the_models_outcome_for_every_case(path):
    assert shell_findings(ROOT / path) == []


def test_a_shell_that_drops_a_param_is_a_parity_finding(monkeypatch):
    real = Shell.parse_params
    monkeypatch.setattr(Shell, "parse_params",
                        staticmethod(lambda specs, form: {k: v for k, v in real(specs, form).items() if k != "reason"}))
    found = shell_findings(RECALL)
    assert any(f.kind == "parity" and "start_recall" in f.case for f in found)


def test_a_shell_whose_words_differ_from_the_gate_is_a_parity_finding(monkeypatch):
    real = Shell.outcome
    monkeypatch.setattr(Shell, "outcome", lambda self, o: real(self, o).replace("Refused (actor)", "Refused (matrix)"))
    found = shell_findings(RECALL)
    assert any(f.kind == "parity" and "the shell's page says" in str(f.detail) for f in found)


def test_a_shell_that_offers_an_action_the_gate_refuses_is_a_parity_finding(monkeypatch):
    real = Shell.actions_table
    monkeypatch.setattr(Shell, "actions_table", lambda self, oid, caller: real(self, oid, caller).replace(
        "Refused (matrix)", "<a href='/o/x/y/do/close_recall'>You may</a> (matrix)"))
    found = shell_findings(RECALL)
    assert any(f.kind == "parity" and f.case.endswith("#allowed") for f in found)
