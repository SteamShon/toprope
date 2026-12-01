"""Boundary values at a precondition's number threshold (ADR-0061 §1)."""
import importlib.util
from pathlib import Path

import pytest

from toprope.decl import Domain, load_domain, load_yaml
from toprope.harness import run_harness
from toprope.harness.cases import _sides, _threshold
from toprope.harness.run import Harness

ROOT = Path(__file__).resolve().parent.parent
REFUNDS = ROOT / "examples/refunds/refunds.domain.yaml"


def boundaries(d):
    return {c.id: (c.instance.data.get("days_since_purchase"), c.expect)
            for c in Harness(d, levels=("model",)).planner.cases() if c.kind == "boundary"}


def test_the_value_that_just_passes_and_the_one_that_just_fails():
    assert boundaries(load_domain(REFUNDS)) == {
        "boundary:refund_order.within-window@7": (7, {"status": "ok", "to": "refunded"}),
        "boundary:refund_order.within-window@8": (8, {"status": "denied", "code": "within-window"})}


def test_an_implementation_off_by_one_at_the_threshold_is_caught():
    spec = importlib.util.spec_from_file_location("refunds_impl_b", ROOT / "examples/refunds/impl.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.WINDOW_DAYS = 8                                   # refunds on day 8 too
    r = run_harness(load_domain(REFUNDS), levels=("model", "impl"), attached={"impl": mod.surface})
    assert {(f.kind, f.case) for f in r.findings} == {("expectation", "boundary:refund_order.within-window@8"),
                                                      ("parity", "boundary:refund_order.within-window@8")}
    assert r.coverage["boundaries"] == 2


@pytest.mark.parametrize("check,found", [
    ("target.days_since_purchase <= 7", ("target", "days_since_purchase", "<=", 7)),
    ("7 >= target.days_since_purchase", ("target", "days_since_purchase", "<=", 7)),
    ("params.amount < 500", ("params", "amount", "<", 500)),
    ("params.amount * 100 <= 5000", None),                  # an expression: no single threshold
    ("target.a <= target.b", None),
])
def test_only_one_value_against_a_number_has_a_threshold(check, found):
    assert _threshold(check) == found


def test_each_comparison_gives_its_two_sides():
    assert [_sides(op, 7) for op in ("<=", "<", ">=", ">", "==")] == [(7, 8), (6, 7), (7, 6), (8, 7), (7, 8)]


def test_a_boundary_another_precondition_decides_is_not_added():
    raw = load_yaml(REFUNDS.read_text())
    raw["actions"]["refund_order"]["preconditions"].insert(0, {
        "id": "recent", "check": "target.days_since_purchase < 5", "reason": "Recent."})
    ids = set(boundaries(Domain.model_validate(raw)))
    # At 7 and 8 days, `recent` fails first: those are not within-window's boundaries.
    assert ids == {"boundary:refund_order.recent@4", "boundary:refund_order.recent@5"}
