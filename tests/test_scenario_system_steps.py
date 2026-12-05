"""A scenario step taken by `system`: what a host observes or records, pinned as an example run.

Before, a scenario could not say `actor: {role: system}` (`unknown role 'system'`), so a flow that
needs the host's step (a read that voids a proposal, a recorded result) could not be pinned.
"""
from pathlib import Path

from toprope.decl import Domain, load_yaml, validate_domain
from toprope.harness import run_harness

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"
REFUNDS = ROOT / "examples/refunds/refunds.domain.yaml"


def _with_scenario(path: Path, steps: list[dict]) -> Domain:
    raw = load_yaml(path.read_text())
    raw["scenarios"] = [*(raw.get("scenarios") or []), {"id": "host-step", "steps": steps}]
    return Domain.model_validate(raw)


def test_a_system_step_is_declared_and_replayed():
    d = _with_scenario(TWO, [{"actor": {"role": "system"}, "do": "hold_seat", "target": "S-1",
                              "expect": {"state": {"S-1.status": "held"}}}])
    assert not [i for i in validate_domain(d) if i.severity == "error"]
    r = run_harness(d, levels=("model",), races=False)
    assert not [f for f in r.findings if f.kind == "flow"]
    assert r.coverage["flows"]["passed"]["model"] == r.coverage["flows"]["total"]


def test_system_in_a_domain_where_no_action_names_it_says_so():
    d = _with_scenario(REFUNDS, [{"actor": {"role": "system"}, "do": "refund_order", "target": "O-3",
                                  "expect": {"state": {"O-3.status": "refunded"}}}])
    issues = [i for i in validate_domain(d) if i.code == "unknown-role"]
    assert len(issues) == 1
    assert "no action names `system`" in issues[0].message
