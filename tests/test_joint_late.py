"""Reactions delivered late and timers firing, as moves of the joint exploration (ADR-0060 §4)."""
import copy
from pathlib import Path

from toprope.decl import Domain, load_yaml
from toprope.harness import run_harness
from toprope.tla import export

VIEW = Path(__file__).resolve().parent / "joint/late-view.domain.yaml"


def raw():
    return load_yaml(VIEW.read_text())


def explore(r):
    return run_harness(Domain.model_validate(r), levels=("model",), races=False).exploration


def moves(e):
    return [(s["action"], s.get("reaction") or s.get("timer"), s.get("target"), s["outcome"])
            for s in e["counterexample"]["steps"]]


def test_within_tolerates_one_late_delivery():
    r = raw()
    r["invariants"][0]["within"] = 1
    e = explore(r)
    assert e["counterexample"] is None and e["complete"] and e["states"] == 6


def test_two_views_wait_on_two_deliveries_in_any_order():
    r = raw()
    r["invariants"][0]["within"] = 1
    r["world"]["fixtures"].append({"SeatView": {"id": "V-2", "seen": "free", "of": "S-1"}})
    e = explore(r)
    # One view is refreshed first; the other is still late in the next settled state.
    assert moves(e) == [("hold_seat", None, "S-1", "ok"), ("refresh_view", "refresh", "V-1", "delivered")]


def test_a_timer_fires_as_its_own_move():
    r = raw()
    r["actions"]["free_seat"]["actor"] = ["system"]                  # only the timer frees a seat
    r["world"]["fixtures"] = [{"Seat": {"id": "S-1", "status": "held"}},
                              {"SeatView": {"id": "V-1", "seen": "held", "of": "S-1"}}]
    e = explore(r)
    assert moves(e) == [("free_seat", "release-held", "S-1", "fired")]


def test_a_timer_fires_once_per_entry_into_its_state():
    r = raw()
    r["actions"]["free_seat"]["actor"] = ["system"]
    r["invariants"][0]["check"] = "true"
    r["world"]["fixtures"] = [{"Seat": {"id": "S-1", "status": "held"}},
                              {"SeatView": {"id": "V-1", "seen": "held", "of": "S-1"}}]
    from toprope.harness.joint import Joint
    from toprope.harness.run import Harness
    j = Joint(Harness(Domain.model_validate(r), levels=("model",)))
    e = j.explore(depth=6)
    assert e["complete"] and e["counterexample"] is None
    # held (armed) → fired: free, refresh queued → held again by the clerk (armed again) → ...
    assert e["states"] == 6


def test_the_tla_export_names_what_it_does_not_model_yet():
    e = export(Domain.model_validate(raw()))
    assert e.left_out == {"reaction refresh": "delivered late as its own move by the explorer, not by TLC yet",
                          "timer release-held": "fired as its own move by the explorer, not by TLC yet",
                          "refresh_view": "SeatView has no matrix"}
