"""A binding change is a decision (ADR-0072 §1, §4).

Before, moving an action to another system or a role to another team changed a binding file and
nothing else: the change check compared rules only, so who decided it, on what facts, was nowhere.
"""
from test_bindings import RUNS_ON, _files

from toprope.check import change_check
from toprope.check.bindings import binding_changes, binding_ref
from toprope.commits import CommitStore
from toprope.decl import binding_of, load_domain

ANA = {"decided_by": "ana", "by": "ana", "by_kind": "person"}


def _pair(tmp_path):
    old = load_domain(_files(tmp_path, RUNS_ON))
    moved = RUNS_ON.replace("[payments-api/refund-job, ledger-stream/refund-sink]", "[refunds-svc/worker]")
    new = load_domain(_files(tmp_path, moved))
    return new, old


def _capability(report):
    return [(p.severity, p.where, p.message) for p in report.checks["capability"].problems]


def test_a_binding_change_lists_what_moved(tmp_path):
    new, old = _pair(tmp_path)
    assert binding_changes(binding_of(new), binding_of(old)) == ["runs_on.refund_order"]
    assert binding_ref(binding_of(new)) != binding_ref(binding_of(old))
    assert binding_ref(binding_of(new)).startswith("b@")


def test_a_binding_change_no_decision_names_is_a_warning(tmp_path):
    new, old = _pair(tmp_path)
    rows = [r for r in _capability(change_check(new, old, examples=5)) if r[1].startswith("binding.")]
    assert rows and rows[0][0] == "warning" and rows[0][1] == "binding.runs_on.refund_order"
    assert "no decision recorded" in rows[0][2] and binding_ref(binding_of(new)) in rows[0][2]
    assert not [r for r in _capability(change_check(old, old, examples=5)) if r[1].startswith("binding.")]


def test_a_decision_naming_the_new_binding_says_so_instead(tmp_path):
    new, old = _pair(tmp_path)
    st = CommitStore(tmp_path / "commits")
    st.decide("refunds", question="Where does refund_order run now that the ledger sink is retired?",
              facts=[{"coordinate": "map:part/ledger-stream/refund-sink.status", "source": "ops:retired.md#L1",
                     "as_of": "2026-12-05T09:00:00+00:00"}],
              changes=[{"kind": "binding", "ref": binding_ref(binding_of(new))}], **ANA)
    rows = [r for r in _capability(change_check(new, old, examples=5, decisions=st.decisions("refunds")))
            if r[1].startswith("binding.")]
    assert rows == [("info", "binding.runs_on.refund_order",
                     "binding b changes runs_on.refund_order, decided in d1 (confirmed)")]



def test_a_decision_may_name_one_key_and_the_others_still_need_theirs(tmp_path):
    """The stage-3 PoC rerun: the ref was the whole binding's hash, so one decision covered every key
    one edit changed. Now `<ref>#<key>` names one key; the bare ref still covers them all."""
    old = load_domain(_files(tmp_path, RUNS_ON))
    two = (RUNS_ON.replace("[payments-api/refund-job, ledger-stream/refund-sink]", "[refunds-svc/worker]")
           .replace("  Order: [orders-db]", "  Order: [orders-db-v2]"))
    new = load_domain(_files(tmp_path, two))
    ref = binding_ref(binding_of(new))
    st = CommitStore(tmp_path / "commits")
    st.decide("refunds", question="Where does refund_order run now?",
              facts=[{"coordinate": "map:part/ledger-stream", "source": "ops:retired.md#L1", "as_of": "2026-12-05T09:00:00+00:00"}],
              changes=[{"kind": "binding", "ref": f"{ref}#runs_on.refund_order"}], **ANA)
    rows = {r[1]: r[0] for r in _capability(change_check(new, old, examples=5, decisions=st.decisions("refunds")))
            if r[1].startswith("binding.")}
    assert rows == {"binding.runs_on.refund_order": "info", "binding.runs_on.Order": "warning"}
    warned = [r for r in _capability(change_check(new, old, examples=5, decisions=st.decisions("refunds")))
              if r[1] == "binding.runs_on.Order"][0][2]
    assert f"{ref}#runs_on.Order" in warned
