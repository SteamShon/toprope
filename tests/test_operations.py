"""Operations that write several objects, cross invariants, and the joint exploration (ADR-0060)."""
import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from toprope.decl import Domain, load_domain, load_yaml, validate_domain
from toprope.exec import Execution
from toprope.harness import run_harness
from toprope.harness.attach import PureSurface, Refused
from toprope.identity import Caller, StaticIdentity
from toprope.semantics.types import Actor
from toprope.store import MemoryEventStore

ROOT = Path(__file__).resolve().parent.parent
TWO = ROOT / "examples/two-stores/two-stores.domain.yaml"


def raw():
    return load_yaml(TWO.read_text())


def flow(r):
    return [(s["action"], s.get("target"), s["outcome"]) for s in r.exploration["counterexample"]["steps"]]


def test_the_explorer_finds_the_stop_between_two_writes_as_a_shortest_flow():
    r = run_harness(load_domain(TWO), levels=("model",), races=False)
    assert r.exploration["mode"] == "joint" and r.exploration["counterexample"]["invariant"] == "held-seat-is-booked"
    assert flow(r) == [("place_booking", "-", "started"), ("hold_seat", "S-1", "stopped")]
    assert [f.kind for f in r.findings] == ["exploration"]
    assert "the worker stops" in r.stories[0]


def test_while_a_run_is_running_a_cross_invariant_is_not_checked():
    """Without stops or failures, the two writes are one run: the state between them is never settled."""
    d = load_domain(TWO)
    from toprope.harness.joint import Joint
    from toprope.harness.run import Harness
    j = Joint(Harness(d, levels=("model",)))
    st = j.explore(depth=1)
    assert st["counterexample"] is None and st["states"] == 2       # the start, and one started run


def test_within_tolerates_that_many_settled_states():
    r_ = raw()
    r_["invariants"][0]["within"] = 1
    r = run_harness(Domain.model_validate(r_), levels=("model",), races=False, explore_depth=6)
    # Stopped (1 settled state) is tolerated; resumed, the step fails twice and the run ends: broken twice.
    assert flow(r) == [("place_booking", "-", "started"), ("hold_seat", "S-1", "stopped"),
                       ("place_booking", "-", "resumed"), ("confirm_booking", "B-1", "failed"),
                       ("confirm_booking", "B-1", "failed")]


def test_an_invariant_that_holds_is_explored_to_the_bound_and_reported():
    r_ = raw()
    r_["invariants"][0]["check"] = "target.status != 'held' or count(referrers('seat')) > 0"
    r = run_harness(Domain.model_validate(r_), levels=("model",), races=False)
    e = r.exploration
    assert r.ok and e["counterexample"] is None and e["complete"] and e["states"] > 4 and e["depth"] == 5


def test_explored_moves_run_on_an_attached_level_and_must_agree():
    def decide(cmd, state):
        if "system" not in cmd["actor"]["roles"]:
            return Refused("actor")
        if cmd["action"] == "hold_seat":
            return [{"status": "held"}] if state["status"] == "free" else Refused("matrix")
        return [{"status": "confirmed"}] if state["status"] == "draft" else Refused("matrix")

    def lazy(cmd, state):            # forgets to confirm: it reports done but writes nothing
        if cmd["action"] == "confirm_booking" and state["status"] == "draft":
            return []
        return decide(cmd, state)

    evolve = lambda st, ev: {**st, **ev}                                   # noqa: E731
    r_ = raw()        # an invariant that holds, so exploration goes past the stop to the second write
    r_["invariants"][0]["check"] = "target.status != 'held' or count(referrers('seat')) > 0"
    d = Domain.model_validate(r_)
    good = run_harness(d, levels=("model", "impl"), races=False,
                       attached={"impl": lambda dd, c: PureSurface(dd, c, decide=decide, evolve=evolve)})
    assert good.ok, good.summary()
    bad = run_harness(d, levels=("model", "impl"), races=False,
                      attached={"impl": lambda dd, c: PureSurface(dd, c, decide=lazy, evolve=evolve)})
    assert any(f.kind == "parity" and f.case.startswith("explore:place_booking step 2") for f in bad.findings)


def _execution(d):
    ids = StaticIdentity({"c": Caller(Actor("cus", "person", ("customer",)))})
    ex = Execution(d, MemoryEventStore(), ids)
    ex.seed_world()
    return ex


def test_execution_runs_the_steps_in_order_and_resumes_without_writing_twice():
    ex = _execution(load_domain(TWO))
    out = ex.run_operation("c", "place_booking", {"seat": "S-1", "booking": "B-1"}, "r1")
    assert [(o["action"], o["status"]) for o in out] == [("hold_seat", "ok"), ("confirm_booking", "ok")]
    assert ex.state("S-1")["status"] == "held" and ex.state("B-1")["status"] == "confirmed"
    again = ex.run_operation("c", "place_booking", {"seat": "S-1", "booking": "B-1"}, "r1")
    assert [o["status"] for o in again] == ["ok", "ok"]            # the stored outcomes, not "already held"
    assert len(ex.history("S-1")) == 2                              # created, held: once
    other = ex.run_operation("c", "place_booking", {"seat": "S-1", "booking": "B-1"}, "r2")
    assert [(o["action"], o["status"], o["code"]) for o in other] == [("hold_seat", "denied", "matrix")]


def test_execution_checks_who_may_start_an_operation():
    r_ = raw()
    r_["roles"] = ["customer", "clerk"]
    ex = Execution(Domain.model_validate(r_), MemoryEventStore(),
                   StaticIdentity({"k": Caller(Actor("kim", "person", ("clerk",)))}))
    ex.seed_world()
    assert ex.run_operation("k", "place_booking", {"seat": "S-1", "booking": "B-1"}, "r")[0]["code"] == "actor"
    assert ex.state("S-1")["status"] == "free"


def test_a_step_must_be_taken_by_system_and_read_only_params():
    r_ = raw()
    r_["actions"]["hold_seat"]["actor"] = ["customer"]
    r_["operations"]["place_booking"]["steps"][1]["target"] = "target.id"
    issues = {(i.code, i.where) for i in validate_domain(Domain.model_validate(r_))}
    assert ("not-system", "operations.place_booking.steps[0].do") in issues
    assert ("unknown-root", "operations.place_booking.steps[1].target") in issues


def test_referrers_is_allowed_in_a_cross_invariant_only():
    r_ = raw()
    assert not [i for i in validate_domain(Domain.model_validate(r_)) if i.severity == "error"]
    r_["invariants"][0]["scope"] = "aggregate"
    assert "referrers-in-invariant" in {i.code for i in validate_domain(Domain.model_validate(r_))}


def test_within_needs_cross_and_enforced_by_names_a_reservation():
    r_ = raw()
    agg = copy.deepcopy(r_)
    agg["invariants"][0].update(scope="aggregate", within=1)
    with pytest.raises(ValidationError, match="`within` is only valid"):
        Domain.model_validate(agg)
    r_["invariants"][0]["enforced_by"] = "a-slot"             # reservations are implemented (ADR-0062 §2)
    assert ("unknown-reservation", "invariants.held-seat-is-booked.enforced_by") in {
        (i.code, i.where) for i in validate_domain(Domain.model_validate(r_))}


def test_the_gate_never_refuses_a_command_for_a_cross_invariant():
    ex = _execution(load_domain(TWO))
    from toprope.semantics.model import SYSTEM
    o = ex._as_system("hold_seat", "S-1", "k")                    # the cross invariant is now broken
    assert o.ok and ex.state("S-1")["status"] == "held"
