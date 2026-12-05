"""The host records what it read or what an outside call returned, as `system` (`Execution.record`).

A host that wraps an existing service observes the world and reports results; before this, it
had only the private `_as_system`, which also took actions no declaration let `system` take.
"""
from pathlib import Path

from toprope.decl import load_domain
from toprope.exec import Execution
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"
REFUNDS = ROOT / "examples/refunds/refunds.domain.yaml"


def _execution(path):
    ex = Execution(load_domain(path), MemoryEventStore(),
                   StaticIdentity({"s": Caller(Actor("sam", "person", ("support",)))}))
    ex.seed_world()
    return ex


def test_the_host_records_an_action_the_declaration_gives_to_system_once_per_key():
    ex = _execution(TWO)
    before = len(ex.store.read("S-1"))
    first = ex.record("hold_seat", "S-1", idempotency_key="seen:S-1:1")
    again = ex.record("hold_seat", "S-1", idempotency_key="seen:S-1:1")
    assert first.ok and again.ok
    assert ex.state("S-1")["status"] == "held"
    assert len([e for e in ex.store.read("S-1")[before:] if e.kind == "domain"]) == 1


def test_an_action_system_may_not_take_is_refused_with_its_fix():
    ex = _execution(REFUNDS)
    out = ex.record("refund_order", "O-3", idempotency_key="k")
    assert (out.status, out.code) == ("denied", "not-system")
    assert "add `system` to refund_order's `actor`" in out.reason
    assert ex.state("O-3")["status"] == "paid"


def test_a_record_needs_its_key_and_valid_params():
    ex = _execution(TWO)
    assert ex.record("hold_seat", "S-1", idempotency_key="").code == "invalid-command"
    assert ex.record("hold_seat", "S-1", {"nope": 1}, idempotency_key="k").code == "invalid-command"
    assert ex.record("no_such", "S-1", idempotency_key="k").code == "unknown-action"
