"""A commit keeps the binding it was made with (ADR-0072 §4).

Before, the commit store kept the declaration only, so `check_commit` never saw a binding: moving an
action to another system needed no decision on the path every change takes. Now the binding is kept
with the commit, a binding-only change is a commit of its own, and the change check reports it
against the decisions recorded.
"""
import pytest
import yaml
from test_bindings import DOMAIN, RUNS_ON

from toprope.check import check_commit
from toprope.check.bindings import binding_ref
from toprope.commits import CommitError, CommitStore
from toprope.kernel.services import LocalKernel
from toprope.workspace import Workspace

ANA = {"id": "ana", "kind": "person"}
MOVED = RUNS_ON.replace("[payments-api/refund-job, ledger-stream/refund-sink]", "[refunds-svc/worker]")


def _files(tmp_path):
    (tmp_path / "refunds.domain.yaml").write_text(DOMAIN)
    (tmp_path / "ops.binding.yaml").write_text(RUNS_ON)
    return tmp_path / "refunds.domain.yaml", tmp_path / "ops.binding.yaml"


def _binding_rows(report):
    return [(p.severity, p.where, p.message) for p in report.checks["capability"].problems if p.where.startswith("binding.")]


def test_a_binding_change_alone_is_a_commit_the_check_reports(tmp_path):
    decl, bind = _files(tmp_path)
    st = CommitStore(tmp_path / "commits")
    first, _ = st.commit(decl, binding=bind)
    assert st.binding("refunds", first.id).runs_on["refund_order"][0] == "payments-api/refund-job"
    bind.write_text(MOVED)
    second, created = st.commit(decl, binding=bind)
    assert created and second.parents == [first.id]
    rows = _binding_rows(check_commit(st, "refunds", second.id, examples=5))
    assert [(s, w) for s, w, _ in rows] == [("warning", "binding.runs_on.refund_order")]
    st.decide("refunds", question="Where does refund_order run once the ledger sink is retired?",
              facts=[{"coordinate": "map:part/ledger-stream", "source": "ops-runbook", "as_of": "2026-12-05T09:00:00+00:00"}],
              changes=[{"kind": "binding", "ref": binding_ref(st.binding("refunds", second.id))}],
              decided_by="ana", by="ana", by_kind="person")
    rows = _binding_rows(check_commit(st, "refunds", second.id, examples=5))
    assert rows == [("info", "binding.runs_on.refund_order", "binding b changes runs_on.refund_order, decided in d1 (confirmed)")]


def test_a_binding_that_names_what_the_declaration_lacks_is_refused(tmp_path):
    decl, bind = _files(tmp_path)
    bind.write_text(RUNS_ON.replace("  Order: [orders-db]", "  Invoice: [orders-db]"))
    with pytest.raises(CommitError) as e:
        CommitStore(tmp_path / "commits").commit(decl, binding=bind)
    assert "Invoice" in str(e.value) and "Fix:" in str(e.value)
    with pytest.raises(CommitError) as e:
        CommitStore(tmp_path / "commits").commit(decl, binding=decl)
    assert "is not a binding" in str(e.value)


def test_the_kernel_commits_the_workspaces_binding_with_its_domain(tmp_path):
    decl, bind = _files(tmp_path)
    (tmp_path / "toprope.workspace.yaml").write_text(yaml.safe_dump(
        {"domain": decl.name, "binding": bind.name, "interview_log": "interview.jsonl", "sources": []}))
    k = LocalKernel(tmp_path, workspace=Workspace(tmp_path))
    out = k.call("commit", {"declaration": decl.name}, caller=ANA)
    assert out["ok"], out
    assert k.commits.binding("refunds", out["id"]).binding == "b"
    bare = LocalKernel(tmp_path / "x")
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / decl.name).write_text(DOMAIN)
    plain = bare.call("commit", {"declaration": decl.name}, caller=ANA)
    assert plain["ok"] and bare.commits.binding("refunds", plain["id"]) is None
