"""An implementation that already exists, attached to the harness (ADR-0060 §5), and the CI
report (§6)."""
import importlib.util
import json
import socket
from pathlib import Path

import pytest

from toprope.decl import load_domain
from toprope.harness import run_harness
from toprope.harness.attach import PureSurface, Refused
from toprope.harness.cli import main as harness_cli
from toprope.harness.mutants import run_surface_mutants

ROOT = Path(__file__).resolve().parent.parent
REFUNDS = ROOT / "examples/refunds/refunds.domain.yaml"
IMPL = ROOT / "examples/refunds/impl.py"


def _impl():
    spec = importlib.util.spec_from_file_location("refunds_impl", IMPL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_an_attached_implementation_runs_the_harness_and_passes():
    r = run_harness(load_domain(REFUNDS), levels=("model", "impl"), attached={"impl": _impl().surface})
    assert r.ok, r.summary()
    assert r.coverage["cells"]["covered"] == {"model": 4, "impl": 4}


def test_an_implementation_that_drifted_is_caught_on_its_level():
    mod = _impl()

    def no_window(command, state):           # forgot the refund window
        out = mod.decide(command, state)
        if isinstance(out, Refused) and out.code == "within-window":
            return [{"type": "OrderRefunded", "order": state["id"]}]
        return out

    def surface(d, clock):
        return PureSurface(d, clock, decide=no_window, evolve=mod.evolve)

    r = run_harness(load_domain(REFUNDS), levels=("model", "impl"), attached={"impl": surface})
    assert not r.ok
    assert {(f.kind, f.level, f.case) for f in r.findings} >= {
        ("expectation", "impl", "precondition:refund_order.within-window")}


def test_every_seeded_break_of_an_attached_level_is_killed():
    out = run_surface_mutants(load_domain(REFUNDS), "impl", _impl().surface)
    assert [m["mutant"] for m in out["killed"]] == [
        "refuse:refund_order", "admit:refund_order", "wrong-state:refund_order.refunded"]
    assert not out["survived"] and all("parity" in m["caught_by"] for m in out["killed"])


def test_a_pure_surface_answers_a_key_it_has_seen_with_the_stored_outcome():
    mod = _impl()
    d = load_domain(REFUNDS)
    s = mod.surface(d, None)
    s.seed("Order", {"id": "O-1", "status": "paid", "days_since_purchase": 1})
    from toprope.semantics.types import Actor
    support = Actor("s", "person", ("support",))
    first = s.do(support, "refund_order", "O-1", {}, "k1")
    assert first["status"] == "ok"
    assert s.do(support, "refund_order", "O-1", {}, "k1") == first      # not refused as already refunded
    assert s.do(support, "refund_order", "O-1", {}, "k2")["code"] == "matrix"


def test_the_ci_report_holds_cells_exploration_and_mutants(tmp_path, capsys):
    out = tmp_path / "report.json"
    with pytest.raises(SystemExit) as e:
        harness_cli(["--domain", str(REFUNDS), "--surface", f"{IMPL}:surface", "--ci", "--json", str(out),
                     "--examples", "20"])
    assert e.value.code == 0, capsys.readouterr().out
    r = json.loads(out.read_text())
    assert r["ok"] and r["levels"] == ["model", "impl"] and r["domain"] == {"name": "refunds", "version": 1}
    assert r["cells"]["covered"] == {"model": 4, "impl": 4}
    assert r["exploration"]["mode"] == "sampled" and r["exploration"]["examples"] == 20
    assert r["mutants"]["score"] == 1.0 and r["tlc"] is None
    assert "version" in r["toprope"]


def test_the_ci_report_fails_on_a_surviving_mutant(tmp_path):
    """A declaration with a precondition no case can make false: its mutant survives."""
    import yaml
    raw = yaml.safe_load(REFUNDS.read_text())
    raw["actions"]["refund_order"]["preconditions"].append({"id": "always", "check": "true", "reason": "Always."})
    f = tmp_path / "d.domain.yaml"
    f.write_text(yaml.safe_dump(raw, sort_keys=False))
    out = tmp_path / "report.json"
    with pytest.raises(SystemExit) as e:
        harness_cli(["--domain", str(f), "--levels", "model,execution", "--ci", "--json", str(out), "--examples", "5"])
    r = json.loads(out.read_text())
    assert e.value.code == 1 and not r["ok"]
    assert [m["mutant"] for m in r["mutants"]["survived"]] == ["skip-precondition:refund_order.always"]


def test_the_impl_level_needs_a_surface():
    with pytest.raises(SystemExit) as e:
        harness_cli(["--domain", str(REFUNDS), "--levels", "model,impl"])
    assert "add --surface MODULE:FACTORY" in str(e.value.code)


def test_the_harness_needs_no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the harness opened a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    from toprope.harness.ci import ci_report
    r = ci_report(load_domain(REFUNDS), levels=("model", "execution", "mcp"), examples=10)
    assert r["ok"], r["summary"]
